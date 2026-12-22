// airdeck-tsnet: Embedded Tailscale (tsnet) HTTPS + WebSocket reverse proxy
// sidecar for AirDeck. Runs a dedicated Tailscale node inside AirDeck without
// requiring the standalone Tailscale desktop app to be installed.
package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"sync"
	"syscall"
	"time"

	"tailscale.com/tsnet"
)

type Event struct {
	Event    string `json:"event"`
	Hostname string `json:"hostname,omitempty"`
	StateDir string `json:"state_dir,omitempty"`
	URL      string `json:"url,omitempty"`
	IP       string `json:"ip,omitempty"`
	DNSName  string `json:"dns_name,omitempty"`
	HTTPS    bool   `json:"https,omitempty"`
	Message  string `json:"message,omitempty"`
}

type EventWriter struct {
	mu  sync.Mutex
	out io.Writer
}

func (w *EventWriter) Emit(ev Event) {
	w.mu.Lock()
	defer w.mu.Unlock()
	b, err := json.Marshal(ev)
	if err != nil {
		return
	}
	_, _ = w.out.Write(append(b, '\n'))
}

func validateTarget(raw string) (*url.URL, error) {
	u, err := url.Parse(strings.TrimSpace(raw))
	if err != nil {
		return nil, fmt.Errorf("invalid target URL: %w", err)
	}
	if u.Scheme != "http" && u.Scheme != "https" {
		return nil, fmt.Errorf("target scheme must be http or https, got %q", u.Scheme)
	}
	host := u.Hostname()
	if host != "127.0.0.1" && host != "localhost" && host != "::1" {
		return nil, fmt.Errorf("refusing non-loopback proxy target %q", host)
	}
	return u, nil
}

func newReverseProxy(target *url.URL) http.Handler {
	proxy := httputil.NewSingleHostReverseProxy(target)
	origDirector := proxy.Director
	proxy.Director = func(req *http.Request) {
		origDirector(req)
		if req.TLS != nil {
			req.Header.Set("X-Forwarded-Proto", "https")
		} else {
			req.Header.Set("X-Forwarded-Proto", "http")
		}
		if req.Host != "" {
			req.Header.Set("X-Forwarded-Host", req.Host)
		}
	}
	proxy.FlushInterval = -1 // immediate flush for streaming responses
	proxy.ErrorHandler = func(w http.ResponseWriter, r *http.Request, err error) {
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusBadGateway)
		_ = json.NewEncoder(w).Encode(map[string]string{
			"error": fmt.Sprintf("AirDeck local server unreachable: %v", err),
		})
	}
	return proxy
}

func defaultStateDir() string {
	home, err := os.UserHomeDir()
	if err != nil || home == "" {
		return ".airdeck-tsnet"
	}
	return filepath.Join(home, ".airdeck", "tsnet")
}

func main() {
	hostname := flag.String("hostname", "airdeck-mac", "Tailscale node hostname")
	stateDir := flag.String("state-dir", defaultStateDir(), "directory for persistent tsnet node state")
	targetRaw := flag.String("target", "http://127.0.0.1:8767", "loopback AirDeck remote HTTP/WS target")
	authKey := flag.String("auth-key", "", "optional Tailscale auth key (or TS_AUTHKEY env)")
	useTLS := flag.Bool("tls", true, "enable automatic Tailscale MagicDNS HTTPS on :443 (falls back to :80)")
	ephemeral := flag.Bool("ephemeral", false, "register an ephemeral Tailscale node")
	flag.Parse()

	events := &EventWriter{out: os.Stdout}

	target, err := validateTarget(*targetRaw)
	if err != nil {
		events.Emit(Event{Event: "error", Message: err.Error()})
		os.Exit(2)
	}

	if err := os.MkdirAll(*stateDir, 0o700); err != nil {
		events.Emit(Event{Event: "error", Message: fmt.Sprintf("cannot create state dir: %v", err)})
		os.Exit(1)
	}

	events.Emit(Event{Event: "starting", Hostname: *hostname, StateDir: *stateDir})

	srv := &tsnet.Server{
		Hostname:  *hostname,
		Dir:       *stateDir,
		Ephemeral: *ephemeral,
		AuthKey:   *authKey,
		Logf:      func(format string, args ...any) {}, // keep stdout clean JSONL
	}
	if srv.AuthKey == "" {
		srv.AuthKey = strings.TrimSpace(os.Getenv("TS_AUTHKEY"))
	}

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()

	// Watch LocalClient status in background to emit interactive login URL immediately.
	authWatchDone := make(chan struct{})
	go func() {
		defer close(authWatchDone)
		lc, err := srv.LocalClient()
		if err != nil {
			return
		}
		lastURL := ""
		ticker := time.NewTicker(400 * time.Millisecond)
		defer ticker.Stop()
		for {
			select {
			case <-ctx.Done():
				return
			case <-ticker.C:
				st, err := lc.StatusWithoutPeers(ctx)
				if err != nil || st == nil {
					continue
				}
				if st.AuthURL != "" && st.AuthURL != lastURL {
					lastURL = st.AuthURL
					events.Emit(Event{Event: "auth_url", URL: st.AuthURL})
				}
				if st.BackendState == "Running" {
					return
				}
			}
		}
	}()

	status, err := srv.Up(ctx)
	if err != nil {
		events.Emit(Event{Event: "error", Message: fmt.Sprintf("tsnet up failed: %v", err)})
		_ = srv.Close()
		os.Exit(1)
	}

	ip := ""
	if len(status.TailscaleIPs) > 0 {
		ip = status.TailscaleIPs[0].String()
	}
	dnsName := ""
	if status.Self != nil {
		dnsName = strings.TrimSuffix(status.Self.DNSName, ".")
	}

	var ln net.Listener
	httpsActive := false
	if *useTLS && dnsName != "" {
		ln, err = srv.ListenTLS("tcp", ":443")
		if err == nil {
			httpsActive = true
		}
	}
	if ln == nil {
		ln, err = srv.Listen("tcp", ":80")
		if err != nil {
			events.Emit(Event{Event: "error", Message: fmt.Sprintf("tsnet listen failed: %v", err)})
			_ = srv.Close()
			os.Exit(1)
		}
	}

	publicURL := ""
	if httpsActive && dnsName != "" {
		publicURL = "https://" + dnsName
	} else if dnsName != "" {
		publicURL = "http://" + dnsName
	} else if ip != "" {
		publicURL = "http://" + ip
	}

	events.Emit(Event{
		Event:    "ready",
		Hostname: *hostname,
		IP:       ip,
		DNSName:  dnsName,
		HTTPS:    httpsActive,
		URL:      publicURL,
	})

	httpSrv := &http.Server{
		Handler:           newReverseProxy(target),
		ReadHeaderTimeout: 15 * time.Second,
	}

	errCh := make(chan error, 1)
	go func() {
		errCh <- httpSrv.Serve(ln)
	}()

	select {
	case <-ctx.Done():
		shutCtx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		defer cancel()
		_ = httpSrv.Shutdown(shutCtx)
		_ = srv.Close()
	case serveErr := <-errCh:
		if serveErr != nil && !errors.Is(serveErr, http.ErrServerClosed) {
			events.Emit(Event{Event: "error", Message: serveErr.Error()})
			_ = srv.Close()
			os.Exit(1)
		}
	}
}
