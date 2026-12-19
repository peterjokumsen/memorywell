package ids

import (
	"crypto/sha1"
	"fmt"
)

// NamespaceURL is the RFC 4122 URL namespace.
var NamespaceURL = [16]byte{
	0x6b, 0xa7, 0xb8, 0x11, 0x9d, 0xad, 0x11, 0xd1,
	0x80, 0xb4, 0x00, 0xc0, 0x4f, 0xd4, 0x30, 0xc8,
}

// UUID5 derives a deterministic name-based UUID (version 5, SHA-1). The seed
// relies on it so the PostgreSQL upsert conflicts across runs.
func UUID5(namespace [16]byte, name string) string {
	hash := sha1.New()
	hash.Write(namespace[:])
	hash.Write([]byte(name))
	sum := hash.Sum(nil)[:16]
	sum[6] = (sum[6] & 0x0f) | 0x50
	sum[8] = (sum[8] & 0x3f) | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", sum[0:4], sum[4:6], sum[6:8], sum[8:10], sum[10:16])
}
