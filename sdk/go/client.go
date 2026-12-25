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
	"time"
)

const defaultOrigin = "https://api.hookstride.com"
const maxResponseBytes = 1 << 20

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
	apiKey string
	events string
	http   http.Client
}

// New creates a client without making a network request.
func New(config Config) (*Client, error) {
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
	u.Path = "/api/v2/events/"
	client := http.Client{}
	if config.HTTPClient != nil {
		client.Transport = config.HTTPClient.Transport
		client.Timeout = config.HTTPClient.Timeout
	}
	if client.Timeout <= 0 {
		client.Timeout = 15 * time.Second
	}
	client.CheckRedirect = func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }
	return &Client{apiKey: config.APIKey, events: u.String(), http: client}, nil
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
	ID                  string `json:"id"`
	Status              string `json:"status"`
	CreditHoldExpiresAt string `json:"credit_hold_expires_at,omitempty"`
}

// SendResult indicates whether Hookstride created or matched an existing event.
type SendResult struct {
	Event   Event
	Created bool
}

// APIError reports an unexpected HTTP status, without echoing response data.
type APIError struct{ StatusCode int }

func (e *APIError) Error() string {
	return fmt.Sprintf("hookstride: event request failed (HTTP %d)", e.StatusCode)
}

// SendEvent submits an event once and does not retry automatically.
func (c *Client) SendEvent(ctx context.Context, input EventInput) (SendResult, error) {
	if !ascii(input.IdempotencyKey, 1, 255, 0x21) {
		return SendResult{}, errors.New("hookstride: idempotency key must have 1–255 printable ASCII characters without spaces")
	}
	if input.Endpoint == "" || !ascii(input.EventType, 1, 160, 0x20) {
		return SendResult{}, errors.New("hookstride: a destination ID and valid event type are required")
	}
	body, err := json.Marshal(struct {
		Endpoint  string `json:"endpoint"`
		EventType string `json:"event_type"`
		Payload   any    `json:"payload"`
	}{input.Endpoint, input.EventType, input.Payload})
	if err != nil {
		return SendResult{}, errors.New("hookstride: payload cannot be encoded as JSON")
	}
	request, err := http.NewRequestWithContext(ctx, http.MethodPost, c.events, bytes.NewReader(body))
	if err != nil {
		return SendResult{}, errors.New("hookstride: could not prepare event request")
	}
	// Keep retries an explicit caller decision, including for a reused transport.
	request.GetBody = nil
	request.Header.Set("Authorization", "Bearer "+c.apiKey)
	request.Header.Set("Content-Type", "application/json")
	request.Header.Set("Idempotency-Key", input.IdempotencyKey)
	request.Header.Set("X-Hookstride-Accept-Held-Events", "1")
	response, err := c.http.Do(request)
	if err != nil {
		if ctx.Err() != nil {
			return SendResult{}, ctx.Err()
		}
		return SendResult{}, errors.New("hookstride: event request could not be completed")
	}
	defer response.Body.Close()

	if response.StatusCode != http.StatusOK && response.StatusCode != http.StatusCreated && response.StatusCode != http.StatusAccepted {
		return SendResult{}, &APIError{StatusCode: response.StatusCode}
	}
	raw, err := io.ReadAll(io.LimitReader(response.Body, maxResponseBytes+1))
	var event Event
	if err != nil || len(raw) > maxResponseBytes || json.Unmarshal(raw, &event) != nil ||
		event.ID == "" || event.Status == "" {
		return SendResult{}, errors.New("hookstride: invalid event response")
	}
	if (response.StatusCode == http.StatusAccepted && event.Status != "held_for_credits") ||
		((event.Status == "held_for_credits" || event.Status == "expired_for_credits") && event.CreditHoldExpiresAt == "") {
		return SendResult{}, errors.New("hookstride: invalid credit-hold response")
	}
	return SendResult{Event: event, Created: response.StatusCode == http.StatusCreated || response.StatusCode == http.StatusAccepted}, nil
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
