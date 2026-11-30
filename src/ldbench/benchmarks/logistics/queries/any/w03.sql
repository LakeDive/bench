-- One query over 140 empty tables (UNION ALL; Trino allows at most 150 stages): 140 table access checks and
-- column requests, no data.
SELECT count(*) AS tables, sum(rows) AS rows
FROM (
SELECT 'meta_0001' AS table_name, count(*) AS rows FROM meta_0001
UNION ALL
SELECT 'meta_0002' AS table_name, count(*) AS rows FROM meta_0002
UNION ALL
SELECT 'meta_0003' AS table_name, count(*) AS rows FROM meta_0003
UNION ALL
SELECT 'meta_0004' AS table_name, count(*) AS rows FROM meta_0004
UNION ALL
SELECT 'meta_0005' AS table_name, count(*) AS rows FROM meta_0005
UNION ALL
SELECT 'meta_0006' AS table_name, count(*) AS rows FROM meta_0006
UNION ALL
SELECT 'meta_0007' AS table_name, count(*) AS rows FROM meta_0007
UNION ALL
SELECT 'meta_0008' AS table_name, count(*) AS rows FROM meta_0008
UNION ALL
SELECT 'meta_0009' AS table_name, count(*) AS rows FROM meta_0009
UNION ALL
SELECT 'meta_0010' AS table_name, count(*) AS rows FROM meta_0010
UNION ALL
SELECT 'meta_0011' AS table_name, count(*) AS rows FROM meta_0011
UNION ALL
SELECT 'meta_0012' AS table_name, count(*) AS rows FROM meta_0012
UNION ALL
SELECT 'meta_0013' AS table_name, count(*) AS rows FROM meta_0013
UNION ALL
SELECT 'meta_0014' AS table_name, count(*) AS rows FROM meta_0014
UNION ALL
SELECT 'meta_0015' AS table_name, count(*) AS rows FROM meta_0015
UNION ALL
SELECT 'meta_0016' AS table_name, count(*) AS rows FROM meta_0016
UNION ALL
SELECT 'meta_0017' AS table_name, count(*) AS rows FROM meta_0017
UNION ALL
SELECT 'meta_0018' AS table_name, count(*) AS rows FROM meta_0018
UNION ALL
SELECT 'meta_0019' AS table_name, count(*) AS rows FROM meta_0019
UNION ALL
SELECT 'meta_0020' AS table_name, count(*) AS rows FROM meta_0020
UNION ALL
SELECT 'meta_0021' AS table_name, count(*) AS rows FROM meta_0021
UNION ALL
SELECT 'meta_0022' AS table_name, count(*) AS rows FROM meta_0022
UNION ALL
SELECT 'meta_0023' AS table_name, count(*) AS rows FROM meta_0023
UNION ALL
SELECT 'meta_0024' AS table_name, count(*) AS rows FROM meta_0024
UNION ALL
SELECT 'meta_0025' AS table_name, count(*) AS rows FROM meta_0025
UNION ALL
SELECT 'meta_0026' AS table_name, count(*) AS rows FROM meta_0026
UNION ALL
SELECT 'meta_0027' AS table_name, count(*) AS rows FROM meta_0027
UNION ALL
SELECT 'meta_0028' AS table_name, count(*) AS rows FROM meta_0028
UNION ALL
SELECT 'meta_0029' AS table_name, count(*) AS rows FROM meta_0029
UNION ALL
SELECT 'meta_0030' AS table_name, count(*) AS rows FROM meta_0030
UNION ALL
SELECT 'meta_0031' AS table_name, count(*) AS rows FROM meta_0031
UNION ALL
SELECT 'meta_0032' AS table_name, count(*) AS rows FROM meta_0032
UNION ALL
SELECT 'meta_0033' AS table_name, count(*) AS rows FROM meta_0033
UNION ALL
SELECT 'meta_0034' AS table_name, count(*) AS rows FROM meta_0034
UNION ALL
SELECT 'meta_0035' AS table_name, count(*) AS rows FROM meta_0035
UNION ALL
SELECT 'meta_0036' AS table_name, count(*) AS rows FROM meta_0036
UNION ALL
SELECT 'meta_0037' AS table_name, count(*) AS rows FROM meta_0037
UNION ALL
SELECT 'meta_0038' AS table_name, count(*) AS rows FROM meta_0038
UNION ALL
SELECT 'meta_0039' AS table_name, count(*) AS rows FROM meta_0039
UNION ALL
SELECT 'meta_0040' AS table_name, count(*) AS rows FROM meta_0040
UNION ALL
SELECT 'meta_0041' AS table_name, count(*) AS rows FROM meta_0041
UNION ALL
SELECT 'meta_0042' AS table_name, count(*) AS rows FROM meta_0042
UNION ALL
SELECT 'meta_0043' AS table_name, count(*) AS rows FROM meta_0043
UNION ALL
SELECT 'meta_0044' AS table_name, count(*) AS rows FROM meta_0044
UNION ALL
SELECT 'meta_0045' AS table_name, count(*) AS rows FROM meta_0045
UNION ALL
SELECT 'meta_0046' AS table_name, count(*) AS rows FROM meta_0046
UNION ALL
SELECT 'meta_0047' AS table_name, count(*) AS rows FROM meta_0047
UNION ALL
SELECT 'meta_0048' AS table_name, count(*) AS rows FROM meta_0048
UNION ALL
SELECT 'meta_0049' AS table_name, count(*) AS rows FROM meta_0049
UNION ALL
SELECT 'meta_0050' AS table_name, count(*) AS rows FROM meta_0050
UNION ALL
SELECT 'meta_0051' AS table_name, count(*) AS rows FROM meta_0051
UNION ALL
SELECT 'meta_0052' AS table_name, count(*) AS rows FROM meta_0052
UNION ALL
SELECT 'meta_0053' AS table_name, count(*) AS rows FROM meta_0053
UNION ALL
SELECT 'meta_0054' AS table_name, count(*) AS rows FROM meta_0054
UNION ALL
SELECT 'meta_0055' AS table_name, count(*) AS rows FROM meta_0055
UNION ALL
SELECT 'meta_0056' AS table_name, count(*) AS rows FROM meta_0056
UNION ALL
SELECT 'meta_0057' AS table_name, count(*) AS rows FROM meta_0057
UNION ALL
SELECT 'meta_0058' AS table_name, count(*) AS rows FROM meta_0058
UNION ALL
SELECT 'meta_0059' AS table_name, count(*) AS rows FROM meta_0059
UNION ALL
SELECT 'meta_0060' AS table_name, count(*) AS rows FROM meta_0060
UNION ALL
SELECT 'meta_0061' AS table_name, count(*) AS rows FROM meta_0061
UNION ALL
SELECT 'meta_0062' AS table_name, count(*) AS rows FROM meta_0062
UNION ALL
SELECT 'meta_0063' AS table_name, count(*) AS rows FROM meta_0063
UNION ALL
SELECT 'meta_0064' AS table_name, count(*) AS rows FROM meta_0064
UNION ALL
SELECT 'meta_0065' AS table_name, count(*) AS rows FROM meta_0065
UNION ALL
SELECT 'meta_0066' AS table_name, count(*) AS rows FROM meta_0066
UNION ALL
SELECT 'meta_0067' AS table_name, count(*) AS rows FROM meta_0067
UNION ALL
SELECT 'meta_0068' AS table_name, count(*) AS rows FROM meta_0068
UNION ALL
SELECT 'meta_0069' AS table_name, count(*) AS rows FROM meta_0069
UNION ALL
SELECT 'meta_0070' AS table_name, count(*) AS rows FROM meta_0070
UNION ALL
SELECT 'meta_0071' AS table_name, count(*) AS rows FROM meta_0071
UNION ALL
SELECT 'meta_0072' AS table_name, count(*) AS rows FROM meta_0072
UNION ALL
SELECT 'meta_0073' AS table_name, count(*) AS rows FROM meta_0073
UNION ALL
SELECT 'meta_0074' AS table_name, count(*) AS rows FROM meta_0074
UNION ALL
SELECT 'meta_0075' AS table_name, count(*) AS rows FROM meta_0075
UNION ALL
SELECT 'meta_0076' AS table_name, count(*) AS rows FROM meta_0076
UNION ALL
SELECT 'meta_0077' AS table_name, count(*) AS rows FROM meta_0077
UNION ALL
SELECT 'meta_0078' AS table_name, count(*) AS rows FROM meta_0078
UNION ALL
SELECT 'meta_0079' AS table_name, count(*) AS rows FROM meta_0079
UNION ALL
SELECT 'meta_0080' AS table_name, count(*) AS rows FROM meta_0080
UNION ALL
SELECT 'meta_0081' AS table_name, count(*) AS rows FROM meta_0081
UNION ALL
SELECT 'meta_0082' AS table_name, count(*) AS rows FROM meta_0082
UNION ALL
SELECT 'meta_0083' AS table_name, count(*) AS rows FROM meta_0083
UNION ALL
SELECT 'meta_0084' AS table_name, count(*) AS rows FROM meta_0084
UNION ALL
SELECT 'meta_0085' AS table_name, count(*) AS rows FROM meta_0085
UNION ALL
SELECT 'meta_0086' AS table_name, count(*) AS rows FROM meta_0086
UNION ALL
SELECT 'meta_0087' AS table_name, count(*) AS rows FROM meta_0087
UNION ALL
SELECT 'meta_0088' AS table_name, count(*) AS rows FROM meta_0088
UNION ALL
SELECT 'meta_0089' AS table_name, count(*) AS rows FROM meta_0089
UNION ALL
SELECT 'meta_0090' AS table_name, count(*) AS rows FROM meta_0090
UNION ALL
SELECT 'meta_0091' AS table_name, count(*) AS rows FROM meta_0091
UNION ALL
SELECT 'meta_0092' AS table_name, count(*) AS rows FROM meta_0092
UNION ALL
SELECT 'meta_0093' AS table_name, count(*) AS rows FROM meta_0093
UNION ALL
SELECT 'meta_0094' AS table_name, count(*) AS rows FROM meta_0094
UNION ALL
SELECT 'meta_0095' AS table_name, count(*) AS rows FROM meta_0095
UNION ALL
SELECT 'meta_0096' AS table_name, count(*) AS rows FROM meta_0096
UNION ALL
SELECT 'meta_0097' AS table_name, count(*) AS rows FROM meta_0097
UNION ALL
SELECT 'meta_0098' AS table_name, count(*) AS rows FROM meta_0098
UNION ALL
SELECT 'meta_0099' AS table_name, count(*) AS rows FROM meta_0099
UNION ALL
SELECT 'meta_0100' AS table_name, count(*) AS rows FROM meta_0100
UNION ALL
SELECT 'meta_0101' AS table_name, count(*) AS rows FROM meta_0101
UNION ALL
SELECT 'meta_0102' AS table_name, count(*) AS rows FROM meta_0102
UNION ALL
SELECT 'meta_0103' AS table_name, count(*) AS rows FROM meta_0103
UNION ALL
SELECT 'meta_0104' AS table_name, count(*) AS rows FROM meta_0104
UNION ALL
SELECT 'meta_0105' AS table_name, count(*) AS rows FROM meta_0105
UNION ALL
SELECT 'meta_0106' AS table_name, count(*) AS rows FROM meta_0106
UNION ALL
SELECT 'meta_0107' AS table_name, count(*) AS rows FROM meta_0107
UNION ALL
SELECT 'meta_0108' AS table_name, count(*) AS rows FROM meta_0108
UNION ALL
SELECT 'meta_0109' AS table_name, count(*) AS rows FROM meta_0109
UNION ALL
SELECT 'meta_0110' AS table_name, count(*) AS rows FROM meta_0110
UNION ALL
SELECT 'meta_0111' AS table_name, count(*) AS rows FROM meta_0111
UNION ALL
SELECT 'meta_0112' AS table_name, count(*) AS rows FROM meta_0112
UNION ALL
SELECT 'meta_0113' AS table_name, count(*) AS rows FROM meta_0113
UNION ALL
SELECT 'meta_0114' AS table_name, count(*) AS rows FROM meta_0114
UNION ALL
SELECT 'meta_0115' AS table_name, count(*) AS rows FROM meta_0115
UNION ALL
SELECT 'meta_0116' AS table_name, count(*) AS rows FROM meta_0116
UNION ALL
SELECT 'meta_0117' AS table_name, count(*) AS rows FROM meta_0117
UNION ALL
SELECT 'meta_0118' AS table_name, count(*) AS rows FROM meta_0118
UNION ALL
SELECT 'meta_0119' AS table_name, count(*) AS rows FROM meta_0119
UNION ALL
SELECT 'meta_0120' AS table_name, count(*) AS rows FROM meta_0120
UNION ALL
SELECT 'meta_0121' AS table_name, count(*) AS rows FROM meta_0121
UNION ALL
SELECT 'meta_0122' AS table_name, count(*) AS rows FROM meta_0122
UNION ALL
SELECT 'meta_0123' AS table_name, count(*) AS rows FROM meta_0123
UNION ALL
SELECT 'meta_0124' AS table_name, count(*) AS rows FROM meta_0124
UNION ALL
SELECT 'meta_0125' AS table_name, count(*) AS rows FROM meta_0125
UNION ALL
SELECT 'meta_0126' AS table_name, count(*) AS rows FROM meta_0126
UNION ALL
SELECT 'meta_0127' AS table_name, count(*) AS rows FROM meta_0127
UNION ALL
SELECT 'meta_0128' AS table_name, count(*) AS rows FROM meta_0128
UNION ALL
SELECT 'meta_0129' AS table_name, count(*) AS rows FROM meta_0129
UNION ALL
SELECT 'meta_0130' AS table_name, count(*) AS rows FROM meta_0130
UNION ALL
SELECT 'meta_0131' AS table_name, count(*) AS rows FROM meta_0131
UNION ALL
SELECT 'meta_0132' AS table_name, count(*) AS rows FROM meta_0132
UNION ALL
SELECT 'meta_0133' AS table_name, count(*) AS rows FROM meta_0133
UNION ALL
SELECT 'meta_0134' AS table_name, count(*) AS rows FROM meta_0134
UNION ALL
SELECT 'meta_0135' AS table_name, count(*) AS rows FROM meta_0135
UNION ALL
SELECT 'meta_0136' AS table_name, count(*) AS rows FROM meta_0136
UNION ALL
SELECT 'meta_0137' AS table_name, count(*) AS rows FROM meta_0137
UNION ALL
SELECT 'meta_0138' AS table_name, count(*) AS rows FROM meta_0138
UNION ALL
SELECT 'meta_0139' AS table_name, count(*) AS rows FROM meta_0139
UNION ALL
SELECT 'meta_0140' AS table_name, count(*) AS rows FROM meta_0140
) t
