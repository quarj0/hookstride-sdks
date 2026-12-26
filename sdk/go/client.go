// Package hookstride sends events and verifies signed Hookstride webhooks.
package hookstride

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"regexp"
	"strings"
	"time"
	"unicode/utf8"
)

const defaultOrigin = "https://api.hookstride.com"
const maxResponseBytes = 1 << 20

var eventIDFormat = regexp.MustCompile(`(?i)^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$`)

var deadlineFormat = regexp.MustCompile(`^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\.[0-9]{1,9})?(Z|[+-]([01][0-9]|2[0-3]):[0-5][0-9])$`)

// Config sets the project's delivery key and optional trusted HTTPS API origin.
// HTTPClient may supply a transport for testing. Redirects are always disabled;
// a default timeout is applied when its Timeout is not positive.
type Config struct {
	APIKey     string
	BaseURL    string
	HTTPClient *http.Client
}

// Client sends events. It is safe to reuse concurrently.
type Client struct {
	apiKey  string
	events  string
	version string
	http    http.Client
}

// New creates a client without making a network request.
func New(config Config) (*Client, error) {
	return newClient(config, "")
}

// NewWithAPIVersion selects v1 or v2 for a trusted HTTPS API origin without
// changing the original Config structure or automatically retrying/falling back.
func NewWithAPIVersion(config Config, apiVersion string) (*Client, error) {
	if apiVersion != "v1" && apiVersion != "v2" {
		return nil, errors.New("hookstride: API version must be v1 or v2")
	}
	return newClient(config, apiVersion)
}

func newClient(config Config, apiVersion string) (*Client, error) {
	if !ascii(config.APIKey, 1, len(config.APIKey), 0x21) {
		return nil, errors.New("hookstride: a project delivery API key is required")
	}
	origin := config.BaseURL
	if origin == "" {
		origin = defaultOrigin
	}
	u, err := url.Parse(origin)
	if err != nil || u.Scheme != "https" || u.Hostname() == "" || u.User != nil ||
		u.Opaque != "" || (u.Path != "" && u.Path != "/") || u.RawPath != "" ||
		u.RawQuery != "" || u.ForceQuery || u.Fragment != "" || u.RawFragment != "" {
		return nil, errors.New("hookstride: base URL must be an HTTPS origin without credentials or a path")
	}
	if apiVersion == "" {
		apiVersion = "v1"
		if strings.EqualFold(u.Host, "api.hookstride.com") || strings.EqualFold(u.Host, "api.hookstride.com:443") ||
			strings.EqualFold(u.Host, "api-dev.hookstride.com") || strings.EqualFold(u.Host, "api-dev.hookstride.com:443") {
			apiVersion = "v2"
		}
	}
	u.Path = "/api/" + apiVersion + "/events/"
	client := http.Client{}
	if config.HTTPClient != nil {
		client.Transport = config.HTTPClient.Transport
		client.Timeout = config.HTTPClient.Timeout
	}
	if client.Timeout <= 0 {
		client.Timeout = 15 * time.Second
	}
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Client{apiKey: config.APIKey, events: u.String(), version: apiVersion, http: client}, nil
}

// String and GoString redact credentials in formatted diagnostics.
func (*Client) String() string   { return "hookstride.Client" }
func (*Client) GoString() string { return "hookstride.Client" }

// EventInput describes a destination, event type and JSON payload. Store a
// stable idempotency key per logical event, and reuse it on retries.
type EventInput struct {
	Endpoint       string
	EventType      string
	Payload        any
	IdempotencyKey string
}

// Event summarizes acceptance, not downstream delivery.
type Event struct {
	ID     string `json:"id"`
	Status string `json:"status"`
}

// EventReceipt carries the full acceptance receipt, including a negotiated
// credit hold deadline in v2. Event is kept unchanged for v0.1 source users.
type EventReceipt struct {
	Event
	CreditHoldExpiresAt string `json:"credit_hold_expires_at,omitempty"`
}

// SendResult indicates whether Hookstride created or matched an existing event.
type SendResult struct {
	Event   Event
	Created bool
}

// ReceiptResult retains the full receipt for clients that need v2 credit holds.
type ReceiptResult struct {
	Event   EventReceipt
	Created bool
}

// APIError reports an unexpected HTTP status, without echoing response data.
type APIError struct{ StatusCode int }

func (e *APIError) Error() string {
	return fmt.Sprintf("hookstride: event request failed (HTTP %d)", e.StatusCode)
}

// SendEvent submits an event once and does not retry automatically.
func (c *Client) SendEvent(ctx context.Context, input EventInput) (SendResult, error) {
	result, err := c.SendEventReceipt(ctx, input)
	return SendResult{Event: result.Event.Event, Created: result.Created}, err
}

// SendEventReceipt submits once and exposes the full v2 credit hold receipt.
// A held receipt is durable acceptance, not delivery. Use the same event data,
// origin, version and idempotency key after an uncertain submission.
func (c *Client) SendEventReceipt(ctx context.Context, input EventInput) (ReceiptResult, error) {
	if !ascii(input.IdempotencyKey, 1, 255, 0x21) {
		return ReceiptResult{}, errors.New("hookstride: idempotency key must have 1–255 printable ASCII characters without spaces")
	}
	if input.Endpoint == "" || !ascii(input.EventType, 1, 160, 0x20) {
		return ReceiptResult{}, errors.New("hookstride: a destination ID and valid event type are required")
	}
	payload, err := json.Marshal(input.Payload)
	if err != nil {
		return ReceiptResult{}, errors.New("hookstride: payload cannot be encoded as JSON")
	}
	limit := 64 * 1024
	v2 := c.version == "v2"
	if v2 {
		limit = 256 * 1024
	}
	if len(payload) > limit {
		return ReceiptResult{}, fmt.Errorf("hookstride: JSON payload exceeds %d bytes", limit)
	}
	body, err := json.Marshal(struct {
		Endpoint  string          `json:"endpoint"`
		EventType string          `json:"event_type"`
		Payload   json.RawMessage `json:"payload"`
	}{input.Endpoint, input.EventType, payload})
	if err != nil {
		return ReceiptResult{}, errors.New("hookstride: payload cannot be encoded as JSON")
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, c.events, bytes.NewReader(body))
	if err != nil {
		return ReceiptResult{}, errors.New("hookstride: could not prepare event request")
	}
	// Keep retries an explicit caller decision, including for a reused transport.
	request.GetBody = nil
	request.Header.Set("Authorization", "Bearer "+c.apiKey)
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("Idempotency-Key", input.IdempotencyKey)
	if v2 {
		request.Header.Set("X-Hookstride-Accept-Held-Events", "1")
	}
	response, err := c.http.Do(request)
	if err != nil {
		if ctx.Err() != nil {
			return ReceiptResult{}, ctx.Err()
		}
		return ReceiptResult{}, errors.New("hookstride: event request could not be completed")
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK && response.StatusCode != http.StatusCreated && !(v2 && response.StatusCode == http.StatusAccepted) {
		return ReceiptResult{}, &APIError{StatusCode: response.StatusCode}
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, maxResponseBytes+1))
	var event EventReceipt
	if err != nil || len(raw) > maxResponseBytes || (v2 && !utf8.Valid(raw)) || json.Unmarshal(raw, &event) != nil ||
		event.ID == "" || event.Status == "" {
		return ReceiptResult{}, errors.New("hookstride: invalid event response")
	}
	if v2 && (!eventIDFormat.MatchString(event.ID) || !validV2Status(event.Status)) {
		return ReceiptResult{}, errors.New("hookstride: invalid event response")
	}
	held := event.Status == "held_for_credits" || event.Status == "expired_for_credits"
	if (!v2 && held) || (response.StatusCode == http.StatusAccepted && event.Status != "held_for_credits") ||
		(held && (response.StatusCode == http.StatusCreated || !validDeadline(event.CreditHoldExpiresAt))) {
		return ReceiptResult{}, errors.New("hookstride: invalid credit-hold response")
	}
	return ReceiptResult{Event: event, Created: response.StatusCode == http.StatusCreated || response.StatusCode == http.StatusAccepted}, nil
}

func validV2Status(status string) bool {
	switch status {
	case "pending", "delivering", "delivered", "failed", "held_for_credits", "expired_for_credits":
		return true
	default:
		return false
	}
}

func validDeadline(value string) bool {
	if !deadlineFormat.MatchString(value) || strings.HasPrefix(value, "0000-") {
		return false
	}
	_, err := time.Parse(time.RFC3339Nano, value)
	return err == nil
}

func ascii(s string, min, max int, floor byte) bool {
	if len(s) < min || len(s) > max {
		return false
	}
	for i := 0; i < len(s); i++ {
		if s[i] < floor || s[i] > 0x7e {
			return false
		}
	}
	return true
}
