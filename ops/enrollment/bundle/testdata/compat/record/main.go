// SPDX-License-Identifier: Apache-2.0

// Command record writes one EnrollmentBundle, every field set, encoded by
// the Marshal of the tree it is built in, to stdout. record.sh builds it in
// a release's tree (ADR 1315, gate 4): the bytes are the release's encoding.
//
// It sits under testdata/ so `go build ./...` and `go test ./...` skip it;
// record.sh copies it into the release's module as cmd/compat-record.
package main

import (
	"fmt"
	"os"
	"reflect"
	"strings"
	"time"

	"github.com/usareur-af/goatcore/ops/enrollment/bundle"
)

var timeType = reflect.TypeOf(time.Time{})

// fill sets v to a value derived from key, the field's cbor key path, so
// every field is present in the encoding and no two fields share a value.
func fill(v reflect.Value, key string) {
	if v.Type() == timeType {
		v.Set(reflect.ValueOf(time.Date(2026, 1, 1, 0, 0, len(key), 0, time.UTC)))
		return
	}
	switch v.Kind() {
	case reflect.String:
		v.SetString(key)
	case reflect.Bool:
		v.SetBool(true)
	case reflect.Uint, reflect.Uint8, reflect.Uint16, reflect.Uint32, reflect.Uint64:
		v.SetUint(uint64(len(key)))
	case reflect.Int, reflect.Int8, reflect.Int16, reflect.Int32, reflect.Int64:
		v.SetInt(int64(len(key)))
	case reflect.Float32, reflect.Float64:
		v.SetFloat(float64(len(key)) + 0.5)
	case reflect.Slice:
		if v.Type().Elem().Kind() == reflect.Uint8 {
			v.SetBytes([]byte(key))
			return
		}
		v.Set(reflect.MakeSlice(v.Type(), 1, 1))
		fill(v.Index(0), key+"[0]")
	case reflect.Map:
		m := reflect.MakeMap(v.Type())
		k := reflect.New(v.Type().Key()).Elem()
		fill(k, key+".key")
		e := reflect.New(v.Type().Elem()).Elem()
		fill(e, key+".value")
		m.SetMapIndex(k, e)
		v.Set(m)
	case reflect.Pointer:
		v.Set(reflect.New(v.Type().Elem()))
		fill(v.Elem(), key)
	case reflect.Struct:
		t := v.Type()
		for i := range t.NumField() {
			f := t.Field(i)
			if !f.IsExported() {
				continue
			}
			name, _, _ := strings.Cut(f.Tag.Get("cbor"), ",")
			if name == "-" {
				continue
			}
			if name == "" {
				name = f.Name
			}
			if key != "" {
				name = key + "." + name
			}
			fill(v.Field(i), name)
		}
	default:
		panic(fmt.Sprintf("record: no value for %s (%s): add one to fill", key, v.Type()))
	}
}

func main() {
	var b bundle.EnrollmentBundle
	fill(reflect.ValueOf(&b).Elem(), "")
	b.Version = bundle.Version
	out, err := b.Marshal()
	if err != nil {
		fmt.Fprintln(os.Stderr, "record:", err)
		os.Exit(1)
	}
	if _, err := os.Stdout.Write(out); err != nil {
		fmt.Fprintln(os.Stderr, "record:", err)
		os.Exit(1)
	}
}
