package hookstride_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	hookstride "github.com/quarj0/hookstride-sdks/sdk/go"
)

func TestSendEvent(t *testing.T) {
	var writes atomic.Int32
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/v1/events/" ||
			r.Header.Get("Authorization") != "Bearer test-key" ||
			r.Header.Get("Idempotency-Key") != "order-123-paid" ||
			r.Header.Get("X-Hookstride-Accept-Held-Events") != "" ||
			r.Header.Get("Content-Type") != "application/json" {
			t.Error("unexpected request")
		}
		var payload map[string]any
		if err := json.NewDecoder(r.Body).Decode(&payload); err != nil ||
			!reflect.DeepEqual(payload, map[string]any{"endpoint": "destination-id", "event_type": "order.paid", "payload": map[string]any{"orderId": "123"}}) {
			t.Error("unexpected JSON body")
		}
		if writes.Add(1) == 1 {
			w.WriteHeader(http.StatusCreated)
		} else {
			w.WriteHeader(http.StatusOK)
		}
		fmt.Fprint(w, `{"id":"event-123","status":"PENDING"}`)
	}))
	defer s.Close()
	c, err := hookstride.New(hookstride.Config{APIKey: "test-key", BaseURL: s.URL, HTTPClient: s.Client()})
	if err != nil {
		t.Fatal(err)
	}
	if strings.Contains(fmt.Sprintf("%v %+v %#v", c, c, c), "test-key") {
		t.Fatal("format included delivery key")
	}
	input := hookstride.EventInput{Endpoint: "destination-id", EventType: "order.paid",
		Payload: map[string]string{"orderId": "123"}, IdempotencyKey: "order-123-paid"}
	for _, expected := range []bool{true, false} {
		result, err := c.SendEvent(context.Background(), input)
		if err != nil || result.Created != expected || result.Event.ID != "event-123" || result.Event.Status != "PENDING" {
			t.Errorf("unexpected acceptance: %+v %v", result, err)
		}
	}
	input.Payload = math.Inf(1)
	if _, err := c.SendEvent(context.Background(), input); err == nil || writes.Load() != 2 {
		t.Error("invalid JSON should not be sent")
	}
}

func TestNegotiatedCreditHold(t *testing.T) {
	const receipt = `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}`
	for _, tc := range []struct {
		status         int
		body           string
		valid, created bool
	}{
		{202, receipt, true, true}, {200, receipt, true, false}, {429, receipt, false, false},
		{202, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"pending"}`, false, false},
		{202, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"held_for_credits"}`, false, false},
		{201, receipt, false, false},
		{202, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"expired_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}`, false, false},
		{202, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"held_for_credits","credit_hold_expires_at":"2026-02-30T00:00:00Z"}`, false, false},
		{202, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00"}`, false, false},
		{201, `{"id":"not-an-event","status":"pending"}`, false, false},
		{201, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"unknown"}`, false, false},
		{202, `{"id":"not-an-event","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}`, false, false},
		{200, "{\"id\":\"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11\",\"status\":\"pending\",\"extra\":\"\xff\"}", false, false},
	} {
		var calls atomic.Int32
		s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			calls.Add(1)
			if r.URL.Path != "/api/v2/events/" || r.Header.Get("Idempotency-Key") != "one" {
				t.Error("wrong v2 route or key")
			}
			if r.Header.Get("X-Hookstride-Accept-Held-Events") != "1" {
				t.Error("missing protocol negotiation")
			}
			w.WriteHeader(tc.status)
			fmt.Fprint(w, tc.body)
		}))
		c, err := hookstride.NewWithAPIVersion(hookstride.Config{APIKey: "fixture", BaseURL: s.URL, HTTPClient: s.Client()}, "v2")
		if err != nil {
			t.Fatal(err)
		}
		result, err := c.SendEventReceipt(context.Background(), hookstride.EventInput{Endpoint: "dest", EventType: "hold.fixture", IdempotencyKey: "one"})
		s.Close()
		if calls.Load() != 1 {
			t.Fatalf("expected exactly one POST, got %d", calls.Load())
		}
		if tc.valid {
			if err != nil || result.Created != tc.created || result.Event.Status != "held_for_credits" || result.Event.CreditHoldExpiresAt != "2026-12-22T00:00:00Z" {
				t.Fatalf("invalid held result %+v %v", result, err)
			}
		} else if err == nil {
			t.Fatalf("accepted invalid status %d", tc.status)
		}
	}
}

type versionTransport func(*http.Request) (*http.Response, error)

func (f versionTransport) RoundTrip(r *http.Request) (*http.Response, error) { return f(r) }

func TestAPIVersionSelection(t *testing.T) {
	for _, tc := range []struct{ origin, explicit, expected string }{
		{"", "", "v2"}, {"https://api.hookstride.com", "v1", "v1"},
		{"https://API.HOOKSTRIDE.COM:443/", "", "v2"}, {"https://api.hookstride.com:8443", "", "v1"},
		{"https://api.hookstride.com:0443", "", "v1"}, {"https://api-dev.hookstride.com", "", "v2"},
		{"https://API-DEV.HOOKSTRIDE.COM:443/", "", "v2"},
		{"https://api-dev.hookstride.com:8443", "", "v1"},
		{"https://api-dev.hookstride.com:0443", "", "v1"},
		{"https://fixture.invalid", "v2", "v2"},
		{"https://api-dev.hookstride.com", "v1", "v1"},
	} {
		var calls int
		transport := versionTransport(func(r *http.Request) (*http.Response, error) {
			calls++
			if r.URL.Path != "/api/"+tc.expected+"/events/" || (r.Header.Get("X-Hookstride-Accept-Held-Events") == "1") != (tc.expected == "v2") {
				t.Fatalf("wrong version path or held header")
			}
			return &http.Response{StatusCode: 201, Body: io.NopCloser(strings.NewReader(`{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"pending"}`)), Header: make(http.Header)}, nil
		})
		config := hookstride.Config{APIKey: "fixture", BaseURL: tc.origin, HTTPClient: &http.Client{Transport: transport}}
		var client *hookstride.Client
		var err error
		if tc.explicit == "" {
			client, err = hookstride.New(config)
		} else {
			client, err = hookstride.NewWithAPIVersion(config, tc.explicit)
		}
		if err != nil {
			t.Fatal(err)
		}
		if _, err := client.SendEvent(context.Background(), hookstride.EventInput{Endpoint: "dest", EventType: "test", IdempotencyKey: "same"}); err != nil || calls != 1 {
			t.Fatalf("unexpected version send: %v, calls %d", err, calls)
		}
	}
	if _, err := hookstride.NewWithAPIVersion(hookstride.Config{APIKey: "fixture"}, "v3"); err == nil {
		t.Fatal("accepted invalid version")
	}
}

func TestRealTLSVersionPayloadBoundariesAndLegacyHeldRejection(t *testing.T) {
	for _, version := range []string{"v1", "v2"} {
		var calls atomic.Int32
		limit := 64 * 1024
		if version == "v2" {
			limit = 256 * 1024
		}
		payload := strings.Repeat("é", (limit-2)/2)
		s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			calls.Add(1)
			if r.URL.Path != "/api/"+version+"/events/" || r.Header.Get("Idempotency-Key") != "stable" {
				t.Error("unexpected request")
			}
			var body struct{ Payload string }
			if json.NewDecoder(r.Body).Decode(&body) != nil || body.Payload != payload {
				t.Error("payload changed")
			}
			w.WriteHeader(201)
			fmt.Fprint(w, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"pending"}`)
		}))
		client, err := hookstride.NewWithAPIVersion(hookstride.Config{APIKey: "fixture", BaseURL: s.URL, HTTPClient: s.Client()}, version)
		if err != nil {
			t.Fatal(err)
		}
		input := hookstride.EventInput{Endpoint: "dest", EventType: "test", Payload: payload, IdempotencyKey: "stable"}
		_, err = client.SendEvent(context.Background(), input)
		if err != nil {
			t.Fatal(err)
		}
		input.Payload = payload + "x"
		if _, err := client.SendEvent(context.Background(), input); err == nil || calls.Load() != 1 {
			t.Fatal("oversized send attempted")
		}
		s.Close()
	}
	for _, code := range []int{200, 202, 429} {
		var calls atomic.Int32
		s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			calls.Add(1)
			if r.Header.Get("X-Hookstride-Accept-Held-Events") != "" {
				t.Error("v1 negotiated held")
			}
			w.WriteHeader(code)
			fmt.Fprint(w, `{"id":"9e2f00b1-a3c4-4e44-a431-e0de7bc73a11","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}`)
		}))
		client, err := hookstride.New(hookstride.Config{APIKey: "fixture", BaseURL: s.URL, HTTPClient: s.Client()})
		if err != nil {
			t.Fatal(err)
		}
		_, err = client.SendEvent(context.Background(), hookstride.EventInput{Endpoint: "dest", EventType: "test", IdempotencyKey: "stable"})
		if err == nil || calls.Load() != 1 {
			t.Fatal("v1 accepted held or retried")
		}
		s.Close()
	}
}

func TestSendEventDoesNotFollowRedirectsOrEchoResponseBody(t *testing.T) {
	var calls atomic.Int32
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		n := calls.Add(1)
		if n == 1 {
			http.Redirect(w, r, "/other", http.StatusTemporaryRedirect)
			return
		}
		w.WriteHeader(http.StatusConflict)
		fmt.Fprint(w, "secret detail")
	}))
	defer s.Close()
	c, err := hookstride.New(hookstride.Config{APIKey: "test-key", BaseURL: s.URL, HTTPClient: s.Client()})
	if err != nil {
		t.Fatal(err)
	}
	input := hookstride.EventInput{Endpoint: "destination-id", EventType: "order.paid", IdempotencyKey: "x"}
	for i, status := range []int{307, 409} {
		_, err := c.SendEvent(context.Background(), input)
		var api *hookstride.APIError
		if !errors.As(err, &api) || api.StatusCode != status || strings.Contains(err.Error(), "secret detail") || calls.Load() != int32(i+1) {
			t.Errorf("unexpected failure: %v", err)
		}
	}
}

func TestVerifyDelivery(t *testing.T) {
	const signature = "v1=eccca03c19670a02b243902d25c6fc84f43048d33aa7586ce4ea5d68ab84d864"
	fixture := hookstride.Verification{
		Body:      []byte(`{"created_at":"2026-12-06T00:00:00+00:00","data":{"message":"café"},"id":"test-event","type":"payment.completed"}`),
		Timestamp: "1796515200", Signature: signature, SigningSecret: "test-secret",
		Now: time.Unix(1796515200, 0), WebhookID: "test-event",
	}
	out, ok := hookstride.VerifyDelivery(fixture)
	if !ok || out.ID != fixture.WebhookID || out.Type != "payment.completed" {
		t.Fatalf("unexpected verification: %+v %v", out, ok)
	}
	changes := []func(*hookstride.Verification){
		func(v *hookstride.Verification) { v.Body = append(v.Body, ' ') },
		func(v *hookstride.Verification) { v.Now = v.Now.Add(301 * time.Second) },
		func(v *hookstride.Verification) { v.Now = v.Now.Add(-301 * time.Second) },
		func(v *hookstride.Verification) { v.Signature = "v2=" + v.Signature[3:] },
		func(v *hookstride.Verification) { v.Timestamp = "0" + v.Timestamp },
	}
	for i, change := range changes {
		bad := fixture
		change(&bad)
		if hookstride.VerifySignature(bad) {
			t.Errorf("accepted invalid signature case %d", i)
		}
	}
	fixture.WebhookID = "ignored-by-verify-signature"
	if !hookstride.VerifySignature(fixture) {
		t.Fatal("signature incorrectly depended on unsigned ID")
	}
	if _, ok := hookstride.VerifyDelivery(fixture); ok {
		t.Fatal("accepted mismatched envelope ID")
	}
}
