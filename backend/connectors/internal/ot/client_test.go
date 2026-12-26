package ot

import (
	"context"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

// piServer answers like PI Web API: two data servers, the first closed to this account, and one point.
func piServer(t *testing.T, seen *[]string) *httptest.Server {
	return httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		*seen = append(*seen, r.URL.RequestURI())
		switch r.URL.Path {
		case "/dataservers":
			_, _ = w.Write([]byte(`{"Items":[{"WebId":"closed"},{"WebId":"S1"}]}`))
		case "/dataservers/S1/points":
			_, _ = w.Write([]byte(`{"Items":[{"WebId":"other","Name":"FT-3047.SP"},{"WebId":"P1","Name":"FT-3047"}]}`))
		case "/streams/P1/recorded":
			if r.URL.Query().Get("startTime") <= r.URL.Query().Get("endTime") {
				t.Error("asked oldest first: a full window would lose its latest readings")
			}
			_, _ = w.Write([]byte(`{"Items":[{"Timestamp":"2026-12-02T00:00:00Z","Value":2,"Good":true},{"Timestamp":"2026-12-01T00:00:00Z","Value":1,"Good":true}]}`))
		default:
			w.WriteHeader(http.StatusForbidden)
		}
	}))
}

func TestPIQueryReadsTheExactTagOldestFirst(t *testing.T) {
	var seen []string
	srv := piServer(t, &seen)
	defer srv.Close()
	to := time.Date(2026, 12, 3, 0, 0, 0, 0, time.UTC)
	points, err := NewPIWebAPIClient(srv.URL, "u", "p").Query(context.Background(), TimeSeriesQuery{Tag: "ft-3047", From: to.AddDate(0, 0, -30), To: to})
	if err != nil || len(points) != 2 || !points[0].Timestamp.Before(points[1].Timestamp) {
		t.Fatalf("got %v, %v", points, err)
	}
}

func TestPIQueryEscapesTagAndScrubsURL(t *testing.T) {
	var seen []string
	srv := piServer(t, &seen)
	c := NewPIWebAPIClient(srv.URL, "u", "p")

	_, err := c.Query(context.Background(), TimeSeriesQuery{Tag: "T-1&scope=evil#x", From: time.Now(), To: time.Now()})
	if err == nil {
		t.Fatal("an unknown tag gave readings")
	}
	if !strings.Contains(seen[len(seen)-1], "nameFilter=T-1%26scope%3Devil%23x&") {
		t.Fatalf("tag not escaped: %q", seen)
	}

	srv.Close() // transport failure: the error must not carry the base URL
	_, err = c.Query(context.Background(), TimeSeriesQuery{Tag: "T", From: time.Now(), To: time.Now()})
	if err == nil || strings.Contains(err.Error(), srv.URL) {
		t.Fatalf("error leaks PI URL: %v", err)
	}
}
