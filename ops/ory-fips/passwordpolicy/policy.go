package passwordpolicy

import (
	"errors"
	"unicode/utf8"
)

// Check enforces the minimum on plaintext credentials.
func Check(password string) error {
	if !utf8.ValidString(password) || utf8.RuneCountInString(password) < 15 {
		return errors.New("choose a password of at least 15 characters")
	}
	return nil
}
