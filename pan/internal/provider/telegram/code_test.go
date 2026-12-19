package telegram

import (
	"testing"

	"github.com/gotd/td/tgerr"

	"pandl/internal/problem"
)

func TestRPCCode(t *testing.T) {
	for name, want := range map[string]string{
		"SESSION_EXPIRED":     "login_expired",
		"SESSION_REVOKED":     "login_expired",
		"API_ID_INVALID":      "api_required",
		"PHONE_CODE_EXPIRED":  "other",
		"INVITE_HASH_EXPIRED": "other",
	} {
		err := friendly(tgerr.New(400, name))
		if code := problem.Code(err); code != want || err.Error() != rpcMessages[name] {
			t.Errorf("%s: %s (%v)", name, code, err)
		}
	}
}
