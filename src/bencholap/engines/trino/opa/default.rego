# Default OPA policy for benchmarks that bring no policy of their own: every operation is allowed and
# there are no row filters or column masks, so a run measures only the cost of asking OPA.
package trino

import rego.v1

default allow := true

# batch endpoint (opa.policy.batched-uri): every resource of the request is allowed
batch contains i if {
	some i, _ in input.action.filterResources
}

# filtering the columns of one table: one index per column
batch contains i if {
	input.action.operation == "FilterColumns"
	count(input.action.filterResources) == 1
	some i, _ in input.action.filterResources[0].table.columns
}

rowFilters := []

batchColumnMasks := []
