package seed

import "time"

// SampleMemoryBody is the synthetic memory text used across seeded documents.
const SampleMemoryBody = "Grandma's 60th birthday was a surprise party in the garden."

// NowISO returns the current UTC time as an ISO 8601 string ending in Z.
func NowISO() string {
	return time.Now().UTC().Format(time.RFC3339Nano)
}

// Contributors returns the four membership rows: 2 owners, 1 full
// contributor and 1 observer, each carrying owner-managed and
// contributor-managed fields.
func Contributors() []map[string]any {
	chron1, chron2 := ChronicleIDs[0], ChronicleIDs[1]
	return []map[string]any{
		{
			"id": "contrib-seed-1", "role": "Owner", "contact": "gaga@example.com",
			"relation": "Grandma", "status": "active",
			"displayAlias": map[string]any{chron1: "Gaga", chron2: "Granny"},
		},
		{
			"id": "contrib-seed-2", "role": "Owner", "contact": "mum@example.com",
			"relation": "Daughter", "status": "active",
			"displayAlias": map[string]any{chron1: "Mum", chron2: "Mum"},
		},
		{
			"id": "contrib-seed-3", "role": "Full Contributor", "contact": "aunt@example.com",
			"relation": "Aunt", "status": "active",
			"displayAlias": map[string]any{chron1: "Auntie", chron2: "Auntie"},
		},
		{
			"id": "contrib-seed-4", "role": "Observer", "contact": "uncle@example.com",
			"relation": "Uncle", "status": "active",
			"displayAlias": map[string]any{chron1: "Uncle", chron2: "Uncle"},
		},
	}
}

// BuildMemory returns the seeded memory document for the first contributor.
func BuildMemory(now string) map[string]any {
	author := Contributors()[0]
	alias := author["displayAlias"].(map[string]any)[ChronicleIDs[0]].(string)
	return map[string]any{
		"id":               MemoryID,
		"householdId":      HouseholdID,
		"chronicleId":      ChronicleIDs[0],
		"contributorId":    author["id"],
		"aliasAtWriteTime": alias,
		"body":             SampleMemoryBody,
		"text":             SampleMemoryBody,
		"topic":            "family-events",
		"date":             "2026-01-15",
		"tags":             []any{"synthetic", "birthday"},
		"source":           "seed",
		"isPrivate":        false,
		"createdAt":        now,
	}
}

func seedFlags(now string) []map[string]any {
	chron1 := ChronicleIDs[0]
	contributors := Contributors()
	author := contributors[0]
	return []map[string]any{
		{
			"id": FlagMemoryID, "householdId": HouseholdID, "chronicleId": chron1,
			"contributorId": author["id"], "type": "memory", "status": "pending",
			"reason": "Possible sensitive detail", "score": 0.82,
			"authorAlias":    author["displayAlias"].(map[string]any)[chron1],
			"contentPreview": SampleMemoryBody,
			"timestamp":      now,
		},
		{
			"id": FlagAliasID, "householdId": HouseholdID, "chronicleId": chron1,
			"contributorId": contributors[2]["id"], "type": "alias", "status": "pending",
			"reason": "Alias change requested", "score": 0.4,
			"authorAlias":    contributors[2]["displayAlias"].(map[string]any)[chron1],
			"contentPreview": contributors[2]["displayAlias"].(map[string]any)[chron1].(string) + " → Aunt",
			"requestedAlias": "Aunt",
			"timestamp":      now,
		},
	}
}
