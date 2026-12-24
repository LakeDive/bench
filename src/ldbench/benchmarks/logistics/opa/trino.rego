# OPA policy of the logistics benchmark. Every decision is a constant or a lookup by user name, so OPA answers
# immediately and a run measures what Trino does with the answers. Keep it in step with ../rules.yaml.
#
#   allow, batch             everything is allowed (metadata discovery and table access only cost the requests)
#   rowFilters               by user, on the 30 operational tables (schemas logistics_*):
#     bench_simple           status = 'ACTIVE' (a column of the table)
#     bench_exists[_narrow|_wide], bench_in[_narrow|_wide], bench_mask_exists
#                            EXISTS / IN sub-query on access_manifest with three selectivities
#     bench_grants[_narrow|_wide], bench_mask_grants
#                            EXISTS sub-query on access_grants for the rows of this user
#   columnMask, batchColumnMasks
#     bench_mask, bench_mask_exists, bench_mask_grants: amount -> NULL, invoice_id -> SHA-256, customer_ref -> last 4 characters
package trino

import rego.v1

default allow := true

batch contains i if {
	some i, _ in input.action.filterResources
}

batch contains i if {
	input.action.operation == "FilterColumns"
	count(input.action.filterResources) == 1
	some i, _ in input.action.filterResources[0].table.columns
}

user := input.context.identity.user

non_operational := {"access_manifest", "access_grants", "wide_events"}

operational(t) if {
	startswith(t.schemaName, "logistics_")
	not t.tableName in non_operational
	not startswith(t.tableName, "meta_")
}

# region / clearance conditions on access_manifest per selectivity (about 17%, 0.3% and 78% of the containers)
condition("mid") := "m.region = 'EMEA' AND m.clearance_level <= 3"

condition("narrow") := "m.region = 'EMEA' AND m.cargo_class = 'HAZMAT' AND m.clearance_level = 1"

condition("wide") := "m.clearance_level <= 4"

exists_filter(t, sel) := sprintf(
	"EXISTS (SELECT 1 FROM %s.%s.access_manifest m WHERE m.manifest_container_id = container_id AND %s)",
	[t.catalogName, t.schemaName, condition(sel)],
)

in_filter(t, sel) := sprintf(
	"container_id IN (SELECT m.manifest_container_id FROM %s.%s.access_manifest m WHERE %s)",
	[t.catalogName, t.schemaName, condition(sel)],
)

# only for the users below, so the name in the text is always one of these constants
grants_filter(t, grantee) := sprintf(
	"EXISTS (SELECT 1 FROM %s.%s.access_grants g WHERE g.grantee = '%s' AND g.granted_container_id = container_id)",
	[t.catalogName, t.schemaName, grantee],
)

grant_users := {"bench_grants", "bench_grants_narrow", "bench_grants_wide", "bench_mask_grants"}

filter_for(u, t) := grants_filter(t, u) if u in grant_users

filter_for("bench_simple", _) := "status = 'ACTIVE'"

filter_for("bench_exists", t) := exists_filter(t, "mid")

filter_for("bench_in", t) := in_filter(t, "mid")

filter_for("bench_exists_narrow", t) := exists_filter(t, "narrow")

filter_for("bench_in_narrow", t) := in_filter(t, "narrow")

filter_for("bench_exists_wide", t) := exists_filter(t, "wide")

filter_for("bench_in_wide", t) := in_filter(t, "wide")

filter_for("bench_mask_exists", t) := exists_filter(t, "mid")

rowFilters contains {"expression": expr} if {
	t := input.action.resource.table
	operational(t)
	expr := filter_for(user, t)
}

masking_users := {"bench_mask", "bench_mask_exists", "bench_mask_grants"}

mask_for("amount") := "CAST(NULL AS DOUBLE)"

mask_for("invoice_id") := "to_hex(sha256(to_utf8(invoice_id)))"

mask_for("customer_ref") := "concat('****', substr(customer_ref, -4))"

columnMask := {"expression": expr} if {
	user in masking_users
	c := input.action.resource.column
	operational(c)
	expr := mask_for(c.columnName)
}

batchColumnMasks contains {"index": i, "viewExpression": {"expression": expr}} if {
	user in masking_users
	some i, r in input.action.filterResources
	operational(r.column)
	expr := mask_for(r.column.columnName)
}
