package auth

import (
	"testing"
	"time"
)

func TestSignAndVerifyToken(t *testing.T) {
	secret := "unit-test-secret"
	tok, err := SignToken(secret, SessionClaims{
		User: "a.vance@datum.eng",
		Role: RoleReviewer,
		Iat:  time.Now().Unix(),
		Exp:  time.Now().Add(time.Hour).Unix(),
	})
	if err != nil {
		t.Fatalf("SignToken: %v", err)
	}
	claims, err := VerifyToken(secret, tok)
	if err != nil {
		t.Fatalf("VerifyToken: %v", err)
	}
	if claims.User != "a.vance@datum.eng" || claims.Role != RoleReviewer {
		t.Fatalf("unexpected claims: %+v", claims)
	}
	if _, err := VerifyToken("wrong-secret", tok); err == nil {
		t.Fatalf("expected invalid signature with wrong secret")
	}
}
