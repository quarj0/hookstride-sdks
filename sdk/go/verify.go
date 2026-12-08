package hookstride

import (
	"crypto/hmac"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"strconv"
	"strings"
	"time"
	"unicode/utf8"
)

// Verification contains the exact request bytes and values from
// X-Webhook-Timestamp and X-Webhook-Signature. WebhookID is used only when
// verifying the default envelope. A zero Now uses the current time and a
// zero Tolerance allows five minutes of skew. Negative tolerance is invalid.
type Verification struct {
	Body          []byte
	Timestamp     string
	Signature     string
	SigningSecret string
	WebhookID     string
	Now           time.Time
	Tolerance     time.Duration
}

// Delivery contains authenticated fields from the default JSON envelope.
type Delivery struct {
	ID        string          `json:"id"`
	Type      string          `json:"type"`
	CreatedAt string          `json:"created_at"`
	Data      json.RawMessage `json:"data"`
}

// VerifySignature authenticates original bytes and checks timestamp freshness.
// It does not authenticate other HTTP headers.
func VerifySignature(input Verification) bool {
	if input.SigningSecret == "" || len(input.Signature) != 67 ||
		!strings.HasPrefix(input.Signature, "v1=") || len(input.Timestamp) == 0 ||
		len(input.Timestamp) > 16 || (len(input.Timestamp) > 1 && input.Timestamp[0] == '0') ||
		input.Tolerance < 0 {
		return false
	}
	for i := range len(input.Timestamp) {
		if input.Timestamp[i] < '0' || input.Timestamp[i] > '9' {
			return false
		}
	}
	seconds, err := strconv.ParseInt(input.Timestamp, 10, 64)
	if err != nil || seconds > 9_007_199_254_740_991 {
		return false
	}
	now := input.Now
	if now.IsZero() {
		now = time.Now()
	}
	if now.Unix() < 0 {
		return false
	}
	tolerance := input.Tolerance
	if tolerance == 0 {
		tolerance = 5 * time.Minute
	}
	// Compare integer seconds without converting an untrusted timestamp to
	// time.Duration or overflowing arithmetic.
	delta := now.Unix() - seconds
	if delta < 0 {
		delta = -delta
	}
	if delta > int64(tolerance/time.Second) {
		return false
	}
	supplied, err := hex.DecodeString(input.Signature[3:])
	if err != nil {
		return false
	}
	mac := hmac.New(sha256.New, []byte(input.SigningSecret))
	mac.Write([]byte(input.Timestamp + "."))
	mac.Write(input.Body)
	return hmac.Equal(mac.Sum(nil), supplied)
}

// VerifyDelivery authenticates the default JSON envelope and confirms that
// X-Webhook-ID matches its signed id. Deduplicate by the returned ID before
// applying side effects. For raw or mapped bodies, use VerifySignature.
func VerifyDelivery(input Verification) (Delivery, bool) {
	if !VerifySignature(input) || !utf8.Valid(input.Body) {
		return Delivery{}, false
	}
	// Decode exact key names: struct unmarshaling also accepts case variants.
	var fields map[string]json.RawMessage
	var out Delivery
	if json.Unmarshal(input.Body, &fields) != nil ||
		json.Unmarshal(fields["id"], &out.ID) != nil || out.ID == "" ||
		out.ID != input.WebhookID ||
		json.Unmarshal(fields["type"], &out.Type) != nil || out.Type == "" ||
		json.Unmarshal(fields["created_at"], &out.CreatedAt) != nil {
		return Delivery{}, false
	}
	// Reject null created_at (which otherwise unmarshals into a zero string).
	if len(fields["created_at"]) == 0 || fields["created_at"][0] != '"' || fields["data"] == nil {
		return Delivery{}, false
	}
	out.Data = fields["data"]
	return out, true
}
