package ids

import "testing"

func TestUUID5(t *testing.T) {
	got := UUID5(NamespaceURL, "mem-seed-1")
	if got != "d9e283db-7ade-54a8-b23b-139ba9e19519" {
		t.Fatalf("UUID5 = %q", got)
	}
	if again := UUID5(NamespaceURL, "mem-seed-1"); again != got {
		t.Fatalf("UUID5 is not deterministic: %q != %q", again, got)
	}
	if other := UUID5(NamespaceURL, "mem-seed-2"); other == got {
		t.Fatal("different names should produce different UUIDs")
	}
	// Version 5 in the third group, RFC 4122 variant in the fourth.
	if got[14] != '5' {
		t.Errorf("version nibble = %c, want 5", got[14])
	}
	if got[19] != '8' && got[19] != '9' && got[19] != 'a' && got[19] != 'b' {
		t.Errorf("variant nibble = %c", got[19])
	}
}
