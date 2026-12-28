# Replay of the reported problems

Mode `base-url`, target `http://127.0.0.1:18080/{family}-{platform}/mcp`.

Verdict: PASS. 106 probes: MATCH 106, MISMATCH 0, ERROR 0, MANUAL 0.
Results hash: `b42aae6bda2ebb663c2ff79ee22d5a4a9ec633bb7602044e48781d8fd0c58f12`.
Ledger rows listed as closed without a probe: 82.

## All probes

| id | row | pilot | tool | disposition | status |
|---|---|---|---|---|---|
| 3D-JAVA-002 | RD2-002 | 3d/java | get_symbol | DISCLOSED | MATCH |
| 3D-JAVA-003 | RD2-003 | 3d/java | get_symbol | DISCLOSED | MATCH |
| 3D-JAVA-004 | RD2-004 | 3d/java | get_product_reference | DISCLOSED | MATCH |
| 3D-JAVA-005 | RD2-005 | 3d/java | get_product_reference | FIXED | MATCH |
| 3D-JAVA-006 | RD2-006 | 3d/java | get_symbol | DISCLOSED | MATCH |
| 3D-JAVA-007 | RD2-007 | 3d/java | get_symbol | DISCLOSED | MATCH |
| 3D-JAVA-009 | RD2-009 | 3d/java | find_examples | OPEN | MATCH |
| 3D-JAVA-010 | RD2-010 | 3d/java | report_index_freshness | FIXED | MATCH |
| 3D-NET-002 | RD2-012 | 3d/net | find_examples | FIXED | MATCH |
| 3D-NET-003 | RD2-013 | 3d/net | get_symbol | DISCLOSED | MATCH |
| 3D-NET-004 | RD2-014 | 3d/net | get_product_reference | DISCLOSED | MATCH |
| 3D-NET-005 | RD2-015 | 3d/net | get_product_reference | DISCLOSED | MATCH |
| 3D-NET-006 | RD2-016 | 3d/net | get_product_reference | DISCLOSED | MATCH |
| 3D-NET-007 | RD2-017 | 3d/net | report_index_freshness | DISCLOSED | MATCH |
| 3D-NET-008 | RD2-018 | 3d/net | get_product_reference | DISCLOSED | MATCH |
| 3D-NET-010 | RD2-020 | 3d/net | get_symbol | DISCLOSED | MATCH |
| 3D-NET-011 | RD2-021 | 3d/net | get_product_reference | DISCLOSED | MATCH |
| 3D-NET-013 | RD2-023 | 3d/net | get_symbol | FIXED | MATCH |
| 3D-NET-014 | RD2-024 | 3d/net | get_symbol | FIXED | MATCH |
| 3D-NET-015 | RD2-025 | 3d/net | search_docs | FIXED | MATCH |
| 3D-PYTHON-001 | RD2-026 | 3d/python | get_product_reference | DISCLOSED | MATCH |
| 3D-PYTHON-002 | RD2-027 | 3d/python | get_product_reference | DISCLOSED | MATCH |
| 3D-PYTHON-003 | RD2-028 | 3d/python | get_symbol | FIXED | MATCH |
| 3D-PYTHON-005 | RD2-030 | 3d/python | find_examples | FIXED | MATCH |
| 3D-PYTHON-006 | RD2-031 | 3d/python | get_product_reference | DISCLOSED | MATCH |
| 3D-PYTHON-007 | RD2-032 | 3d/python | find_examples | FIXED | MATCH |
| 3D-PYTHON-008 | RD2-033 | 3d/python | get_product_reference | DISCLOSED | MATCH |
| 3D-PYTHON-009 | RD2-034 | 3d/python | get_symbol | DISCLOSED | MATCH |
| 3D-PYTHON-010 | RD2-035 | 3d/python | get_product_reference | DISCLOSED | MATCH |
| 3D-TYPESCRIPT-003 | RD2-039 | 3d/typescript | find_examples | OPEN | MATCH |
| 3D-TYPESCRIPT-005 | RD2-041 | 3d/typescript | get_product_reference | FIXED | MATCH |
| 3D-TYPESCRIPT-007 | RD2-043 | 3d/typescript | report_index_freshness | FIXED | MATCH |
| 3D-TYPESCRIPT-008 | RD2-044 | 3d/typescript | get_symbol | DISCLOSED | MATCH |
| 3D-TYPESCRIPT-009 | RD2-045 | 3d/typescript | lookup | ACCEPTED(P3) | MATCH |
| BARCODE-PY-002 | RD2-047 | barcode/python | get_product_reference | DISCLOSED | MATCH |
| BARCODE-PY-004 | RD2-049 | barcode/python | get_product_reference | ACCEPTED(P3) | MATCH |
| BARCODE-PY-005 | RD2-050 | barcode/python | get_symbol | ACCEPTED(P3) | MATCH |
| BARCODE-PY-006 | RD2-051 | barcode/python | get_symbol | DISCLOSED | MATCH |
| CELLS-CPP-002 | RD2-053 | cells/cpp | get_product_reference | FIXED | MATCH |
| CELLS-CPP-003 | RD2-054 | cells/cpp | find_examples | FIXED | MATCH |
| CELLS-CPP-004 | RD2-055 | cells/cpp | get_symbol | DISCLOSED | MATCH |
| CELLS-CPP-005 | RD2-056 | cells/cpp | get_product_reference | FIXED | MATCH |
| CELLS-CPP-006 | RD2-057 | cells/cpp | report_index_freshness | FIXED | MATCH |
| CELLS-CPP-009 | RD2-060 | cells/cpp | search_symbols | ACCEPTED(P3) | MATCH |
| CELLS-GO-001 | RD2-061 | cells/go | get_symbol | DISCLOSED | MATCH |
| CELLS-GO-002 | RD2-062 | cells/go | get_product_reference | DISCLOSED | MATCH |
| CELLS-GO-004 | RD2-064 | cells/go | report_index_freshness | FIXED | MATCH |
| CELLS-GO-005 | RD2-065 | cells/go | get_symbol | DEFINITIONAL | MATCH |
| CELLS-GO-006 | RD2-066 | cells/go | search_symbols | FIXED | MATCH |
| CELLS-GO-007 | RD2-067 | cells/go | get_symbol | FIXED | MATCH |
| CELLS-GO-008 | RD2-068 | cells/go | get_product_reference | FIXED | MATCH |
| CELLS-GO-009 | RD2-069 | cells/go | get_product_reference | FIXED | MATCH |
| CELLS-GO-010 | RD2-070 | cells/go | get_symbol | DEFINITIONAL | MATCH |
| CELLS-GO-011 | RD2-071 | cells/go | get_symbol | DISCLOSED | MATCH |
| CELLS-JAVA-001 | RD2-072 | cells/java | get_symbol | DISCLOSED | MATCH |
| CELLS-JAVA-003 | RD2-074 | cells/java | get_product_reference | FIXED | MATCH |
| CELLS-JAVA-004 | RD2-075 | cells/java | search_docs | FIXED | MATCH |
| CELLS-NET-002 | RD2-077 | cells/net | get_symbol | DISCLOSED | MATCH |
| CELLS-NET-003 | RD2-078 | cells/net | find_examples | DISCLOSED | MATCH |
| CELLS-NET-004 | RD2-079 | cells/net | get_symbol | DISCLOSED | MATCH |
| CELLS-NET-006 | RD2-081 | cells/net | report_index_freshness | FIXED | MATCH |
| CELLS-PY-001 | RD2-083 | cells/python | get_product_reference | FIXED | MATCH |
| CELLS-PY-002 | RD2-084 | cells/python | get_symbol | DISCLOSED | MATCH |
| CELLS-PY-003 | RD2-085 | cells/python | get_symbol | DISCLOSED | MATCH |
| CELLS-PY-004 | RD2-086 | cells/python | get_symbol | DISCLOSED | MATCH |
| CELLS-PY-005 | RD2-087 | cells/python | get_symbol | DISCLOSED | MATCH |
| CELLS-PY-006 | RD2-088 | cells/python | find_examples | FIXED | MATCH |
| CELLS-PY-007 | RD2-089 | cells/python | search_docs | FIXED | MATCH |
| CELLS-PY-008 | RD2-090 | cells/python | get_symbol | FIXED | MATCH |
| CELLS-PY-009 | RD2-091 | cells/python | report_index_freshness | DISCLOSED | MATCH |
| CELLS-PY-010 | RD2-092 | cells/python | get_product_reference | ACCEPTED(P3) | MATCH |
| CELLS-PY-011 | RD2-093 | cells/python | search_symbols | DISCLOSED | MATCH |
| CELLS-RUST-002 | RD2-095 | cells/rust | find_examples | FIXED | MATCH |
| CELLS-RUST-003 | RD2-096 | cells/rust | get_product_reference | DISCLOSED | MATCH |
| CELLS-RUST-004 | RD2-097 | cells/rust | find_examples | FIXED | MATCH |
| CELLS-RUST-005 | RD2-098 | cells/rust | get_symbol | DEFINITIONAL | MATCH |
| CELLS-RUST-006 | RD2-099 | cells/rust | get_symbol | DISCLOSED | MATCH |
| CELLS-RUST-007 | RD2-100 | cells/rust | search_docs | FIXED | MATCH |
| CELLS-RUST-008 | RD2-101 | cells/rust | report_index_freshness | FIXED | MATCH |
| CELLS-RUST-010 | RD2-103 | cells/rust | get_product_reference | ACCEPTED(P3) | MATCH |
| CELLS-RUST-011 | RD2-104 | cells/rust | get_product_reference | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-001 | RD2-105 | cells/typescript | get_product_reference | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-002 | RD2-106 | cells/typescript | find_examples | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-003 | RD2-107 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-004 | RD2-108 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-005 | RD2-109 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-006 | RD2-110 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-007 | RD2-111 | cells/typescript | get_product_reference | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-008 | RD2-112 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-009 | RD2-113 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-011 | RD2-115 | cells/typescript | get_symbol | DISCLOSED | MATCH |
| CELLS-TYPESCRIPT-012 | RD2-116 | cells/typescript | get_product_reference | DISCLOSED | MATCH |
| EMAIL-CPP-001 | RD2-117 | email/cpp | get_symbol | DISCLOSED | MATCH |
| EMAIL-CPP-002 | RD2-118 | email/cpp | get_symbol | DISCLOSED | MATCH |
| EMAIL-CPP-003 | RD2-119 | email/cpp | get_symbol | DISCLOSED | MATCH |
| EMAIL-CPP-004 | RD2-120 | email/cpp | get_symbol | DISCLOSED | MATCH |
| EMAIL-CPP-005 | RD2-121 | email/cpp | find_examples | FIXED | MATCH |
| EMAIL-CPP-006 | RD2-122 | email/cpp | get_product_reference | FIXED | MATCH |
| EMAIL-CPP-007 | RD2-123 | email/cpp | get_symbol | ACCEPTED(P3) | MATCH |
| EMAIL-PY-005 | RD2-135 | email/python | get_symbol | FIXED | MATCH |
| EMAIL-PY-006 | RD2-136 | email/python | get_symbol | DISCLOSED | MATCH |
| EMAIL-PY-007 | RD2-137 | email/python | search_docs | DISCLOSED | MATCH |
| EML-NET-003 | RD2-127 | email/net | get_symbol | DISCLOSED | MATCH |
| EML-NET-006 | RD2-130 | email/net | get_symbol | ACCEPTED(P3) | MATCH |
| HTML-PY-006 | RD2-143 | html/python | find_examples | FIXED | MATCH |
| HTML-PY-008 | RD2-145 | html/python | search_docs | ACCEPTED(P3) | MATCH |
