// Independent downstream consumer. Compile and execute unchanged against
// genuine published v0.1.0 and the candidate replacement module.
package main

import (
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"

	hookstride "github.com/quarj0/hookstride-sdks/sdk/go"
)

func main() {
	calls := 0
	server := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if r.URL.Path != "/api/v1/events/" || r.Header.Get("Authorization") != "Bearer fixture" ||
			r.Header.Get("Idempotency-Key") != "one" || r.Header.Get("X-Hookstride-Accept-Held-Events") != "" {
			panic("legacy wire contract changed")
		}
		w.WriteHeader(201)
		fmt.Fprint(w, `{"id":"legacy","status":"pending"}`)
	}))
	defer server.Close()

	// Positional literals intentionally verify the published exported struct
	// layouts, not only the more usual keyed literals.
	config := hookstride.Config{"fixture", server.URL, server.Client()}
	input := hookstride.EventInput{"destination", "test", map[string]any{"value": 1}, "one"}
	expected := hookstride.SendResult{hookstride.Event{"legacy", "pending"}, true}
	client, err := hookstride.New(config)
	if err != nil {
		panic(err)
	}
	result, err := client.SendEvent(context.Background(), input)
	if err != nil || result != expected || calls != 1 {
		panic("legacy client contract failed")
	}
	fmt.Println("Legacy Go v0.1.0 consumer compatible")
}
