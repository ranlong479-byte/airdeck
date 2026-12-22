package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"
)

func TestValidateTargetLoopbackOnly(t *testing.T) {
	u, err := validateTarget("http://127.0.0.1:8767")
	if err != nil {
		t.Fatalf("expected loopback target to pass: %v", err)
	}
	if u.Host != "127.0.0.1:8767" {
		t.Fatalf("unexpected host: %s", u.Host)
	}

	if _, err := validateTarget("http://192.168.1.10:8767"); err == nil {
		t.Fatal("expected non-loopback target to be refused")
	}
	if _, err := validateTarget("ftp://127.0.0.1:8767"); err == nil {
		t.Fatal("expected non-http scheme to be refused")
	}
}

func TestReverseProxyPreservesAuthAndCookies(t *testing.T) {
	backend := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer secret123" {
			t.Errorf("missing Authorization header: %q", r.Header.Get("Authorization"))
		}
		if c, err := r.Cookie("freefall_remote_session"); err != nil || c.Value != "tok" {
			t.Errorf("missing session cookie")
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	}))
	defer backend.Close()

	u, err := url.Parse(backend.URL)
	if err != nil {
		t.Fatal(err)
	}
	proxy := httptest.NewServer(newReverseProxy(u))
	defer proxy.Close()

	req, err := http.NewRequest("GET", proxy.URL+"/api/observe", nil)
	if err != nil {
		t.Fatal(err)
	}
	req.Header.Set("Authorization", "Bearer secret123")
	req.AddCookie(&http.Cookie{Name: "freefall_remote_session", Value: "tok"})

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		t.Fatal(err)
	}
	defer resp.Body.Close()
	body, _ := io.ReadAll(resp.Body)
	if resp.StatusCode != 200 || string(body) != `{"ok":true}` {
		t.Fatalf("unexpected proxy response: %d %s", resp.StatusCode, string(body))
	}
}

func TestEventWriterEmitsValidJSONL(t *testing.T) {
	var buf bytes.Buffer
	ew := &EventWriter{out: &buf}
	ew.Emit(Event{Event: "ready", IP: "100.64.0.1", DNSName: "airdeck-mac.tail.ts.net", HTTPS: true, URL: "https://airdeck-mac.tail.ts.net"})

	var decoded Event
	if err := json.Unmarshal(buf.Bytes(), &decoded); err != nil {
		t.Fatalf("invalid json output: %v", err)
	}
	if decoded.Event != "ready" || decoded.IP != "100.64.0.1" || !decoded.HTTPS {
		t.Fatalf("unexpected event: %+v", decoded)
	}
}
