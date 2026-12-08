package main

import "testing"

func TestDBPasswordLen(t *testing.T) {
	for _, c := range []struct {
		dsn, pgpassword string
		n               int
		ok              bool
	}{
		{"postgres://postgres:abcdefghi@pg:5432/kratos?sslmode=disable", "", 9, true},
		{"postgres://postgres:abcdefghijklmn@pg:5432/kratos?sslmode=disable", "", 14, true},
		{"postgresql://u:%41%42%43@pg/db", "", 3, true},
		{"postgres://u@pg/db?password=abcdefghijklmnop", "", 16, true},
		{"postgres://u@pg/db?sslmode=verify-full", "", 0, false},
		{"postgres://u@pg/db", "shortpw", 7, true},
		{"host=pg user=u password='a b\\'c' dbname=d", "", 5, true},
		{"host=pg password=abcdefghijklmn", "", 14, true},
		{"host=pg user=u", "", 0, false},
		{"memory", "", 0, false},
		{"", "", 0, false},
	} {
		n, ok := goatDBPasswordLen(c.dsn, c.pgpassword)
		if n != c.n || ok != c.ok {
			t.Errorf("goatDBPasswordLen(%q, %q) = %d, %v; want %d, %v", c.dsn, c.pgpassword, n, ok, c.n, c.ok)
		}
	}
}
