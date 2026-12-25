package hookstride_test

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	hookstride "github.com/quarj0/webhook-reliability-api/sdk/go"
)

func TestSendEvent(t *testing.T) {
	var writes atomic.Int32
	s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/v2/events/" ||
			r.Header.Get("Authorization") != "Bearer test-key" ||
			r.Header.Get("Idempotency-Key") != "order-123-paid" ||
			r.Header.Get("X-Hookstride-Accept-Held-Events") != "1" ||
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
	const receipt = `{"id":"event","status":"held_for_credits","credit_hold_expires_at":"2026-12-22T00:00:00Z"}`
	for _, tc := range []struct {
		status         int
		body           string
		valid, created bool
	}{
		{202, receipt, true, true}, {200, receipt, true, false}, {429, receipt, false, false},
		{202, `{"id":"event","status":"pending"}`, false, false},
		{202, `{"id":"event","status":"held_for_credits"}`, false, false},
	} {
		s := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			if r.Header.Get("X-Hookstride-Accept-Held-Events") != "1" {
				t.Error("missing protocol negotiation")
			}
			w.WriteHeader(tc.status)
			fmt.Fprint(w, tc.body)
		}))
		c, err := hookstride.New(hookstride.Config{APIKey: "fixture", BaseURL: s.URL, HTTPClient: s.Client()})
		if err != nil {
			t.Fatal(err)
		}
		result, err := c.SendEvent(context.Background(), hookstride.EventInput{Endpoint: "dest", EventType: "hold.fixture", IdempotencyKey: "one"})
		s.Close()
		if tc.valid {
			if err != nil || result.Created != tc.created || result.Event.Status != "held_for_credits" || result.Event.CreditHoldExpiresAt != "2026-12-22T00:00:00Z" {
				t.Fatalf("invalid held result %+v %v", result, err)
			}
		} else if err == nil {
			t.Fatalf("accepted invalid status %d", tc.status)
		}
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
