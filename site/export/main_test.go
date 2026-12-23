package main

import (
	"os"
	"strings"
	"testing"
)

// The export rewrites viewer/ui/index.html; this fails when that file changes in
// a way the rewrite does not cover.
func TestLevelPageRewritesViewerShell(t *testing.T) {
	shell, err := os.ReadFile("../../viewer/ui/index.html")
	if err != nil {
		t.Fatal(err)
	}
	page, err := levelPage(string(shell), level{RequestsPerMinute: 16, Slug: "16-requests-per-minute"})
	if err != nil {
		t.Fatal(err)
	}
	for _, rootRelative := range []string{`href="/"`, `href="/trips"`, `src="/static/`} {
		if strings.Contains(page, rootRelative) {
			t.Errorf("page still has %s", rootRelative)
		}
	}
}
