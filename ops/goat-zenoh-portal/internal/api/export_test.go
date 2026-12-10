package api

// SetCollectRotatedHook runs f in every collection right after the slot's key
// is rotated, and returns the function that removes it.
func SetCollectRotatedHook(f func()) func() {
	testHookCollectRotated = f
	return func() { testHookCollectRotated = nil }
}
