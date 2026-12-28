# Replay of the reported problems

Mode `base-url`, target `http://127.0.0.1:18080/{family}-{platform}/mcp`.

Verdict: PASS. 98 probes: MATCH 98, MISMATCH 0, ERROR 0, MANUAL 0.
Results hash: `30e93f6f593961d5a10abad2d76c447353dd8f2aea6a28dc7e66bd39cacc508b`.
Ledger rows listed as closed without a probe: 82.

## All probes

| id | row | pilot | tool | disposition | status |
|---|---|---|---|---|---|
| IMAGING-NET-001 | RD2-146 | imaging/net | get_symbol | DISCLOSED | MATCH |
| IMAGING-NET-002 | RD2-147 | imaging/net | get_symbol | DISCLOSED | MATCH |
| IMAGING-NET-003 | RD2-148 | imaging/net | get_symbol | DISCLOSED | MATCH |
| IMAGING-NET-004 | RD2-149 | imaging/net | get_product_reference | DISCLOSED | MATCH |
| IMAGING-NET-005 | RD2-150 | imaging/net | get_product_reference | FIXED | MATCH |
| IMAGING-NET-007 | RD2-152 | imaging/net | find_examples | OPEN | MATCH |
| IMAGING-NET-008 | RD2-153 | imaging/net | get_symbol | DISCLOSED | MATCH |
| IMAGING-NET-009 | RD2-154 | imaging/net | search_symbols | DISCLOSED | MATCH |
| IMAGING-NET-010 | RD2-155 | imaging/net | get_product_reference | ACCEPTED(P3) | MATCH |
| IMAGING-NET-012 | RD2-157 | imaging/net | get_symbol | ACCEPTED(P3) | MATCH |
| LONGQ-001 | RD2-286 | pdf/net | lookup | OPEN | MATCH |
| NOTE-PY-002 | RD2-159 | note/python | get_symbol | DISCLOSED | MATCH |
| NOTE-PY-003 | RD2-160 | note/python | list_recent_changes | FIXED | MATCH |
| NOTE-PY-004 | RD2-161 | note/python | search_symbols | FIXED | MATCH |
| NOTE-PY-006 | RD2-163 | note/python | get_product_reference | DISCLOSED | MATCH |
| NOTE-PY-007 | RD2-164 | note/python | get_symbol | FIXED | MATCH |
| NOTE-PY-008 | RD2-165 | note/python | get_symbol | DISCLOSED | MATCH |
| PAGE-PYTHON-001 | RD2-167 | page/python | find_examples | FIXED | MATCH |
| PAGE-PYTHON-002 | RD2-168 | page/python | get_product_reference | FIXED | MATCH |
| PAGE-PYTHON-003 | RD2-169 | page/python | get_product_reference | DISCLOSED | MATCH |
| PAGE-PYTHON-004 | RD2-170 | page/python | report_index_freshness | FIXED | MATCH |
| PAGE-PYTHON-005 | RD2-171 | page/python | get_symbol | DISCLOSED | MATCH |
| PAGE-PYTHON-006 | RD2-172 | page/python | get_product_reference | DISCLOSED | MATCH |
| PAGE-PYTHON-009 | RD2-175 | page/python | get_symbol | DISCLOSED | MATCH |
| PDF-CPP-001 | RD2-176 | pdf/cpp | get_symbol | DISCLOSED | MATCH |
| PDF-CPP-002 | RD2-177 | pdf/cpp | find_examples | FIXED | MATCH |
| PDF-CPP-003 | RD2-178 | pdf/cpp | get_product_reference | DEFINITIONAL | MATCH |
| PDF-CPP-005 | RD2-180 | pdf/cpp | find_examples | FIXED | MATCH |
| PDF-CPP-006 | RD2-181 | pdf/cpp | report_index_freshness | FIXED | MATCH |
| PDF-CPP-007 | RD2-182 | pdf/cpp | get_symbol | DISCLOSED | MATCH |
| PDF-CPP-008 | RD2-183 | pdf/cpp | find_examples | FIXED | MATCH |
| PDF-CPP-010 | RD2-185 | pdf/cpp | get_product_reference | FIXED | MATCH |
| PDF-CPP-011 | RD2-186 | pdf/cpp | find_examples | ACCEPTED(P3) | MATCH |
| PDF-CPP-012 | RD2-187 | pdf/cpp | get_product_reference | ACCEPTED(P3) | MATCH |
| PDF-GO-001 | RD2-188 | pdf/go | search_symbols | FIXED | MATCH |
| PDF-GO-002 | RD2-189 | pdf/go | find_examples | FIXED | MATCH |
| PDF-GO-003 | RD2-190 | pdf/go | find_examples | FIXED | MATCH |
| PDF-GO-004 | RD2-191 | pdf/go | get_product_reference | DISCLOSED | MATCH |
| PDF-GO-005 | RD2-192 | pdf/go | search_docs | FIXED | MATCH |
| PDF-GO-006 | RD2-193 | pdf/go | search_symbols | ACCEPTED(P3) | MATCH |
| PDF-GO-007 | RD2-194 | pdf/go | get_product_reference | ACCEPTED(P3) | MATCH |
| PDF-JAVA-001 | RD2-195 | pdf/java | get_symbol | DISCLOSED | MATCH |
| PDF-JAVA-002 | RD2-196 | pdf/java | get_symbol | DISCLOSED | MATCH |
| PDF-JAVA-004 | RD2-198 | pdf/java | find_examples | OPEN | MATCH |
| PDF-JAVA-006 | RD2-200 | pdf/java | get_product_reference | FIXED | MATCH |
| PDF-NET-002 | RD2-203 | pdf/net | find_examples | OPEN | MATCH |
| PDF-NET-003 | RD2-204 | pdf/net | find_examples | FIXED | MATCH |
| PDF-NET-004 | RD2-205 | pdf/net | report_index_freshness | FIXED | MATCH |
| PDF-NET-005 | RD2-206 | pdf/net | get_symbol | DISCLOSED | MATCH |
| PDF-NET-006 | RD2-207 | pdf/net | report_index_freshness | FIXED | MATCH |
| PDF-NET-007 | RD2-208 | pdf/net | get_symbol | FIXED | MATCH |
| PDF-PYTHON-001 | RD2-210 | pdf/python | get_symbol | DISCLOSED | MATCH |
| PDF-PYTHON-002 | RD2-211 | pdf/python | find_examples | FIXED | MATCH |
| PDF-PYTHON-004 | RD2-213 | pdf/python | find_examples | FIXED | MATCH |
| PDF-PYTHON-005 | RD2-214 | pdf/python | get_product_reference | FIXED | MATCH |
| PDF-PYTHON-007 | RD2-216 | pdf/python | search_symbols | DISCLOSED | MATCH |
| PDF-TS-004 | RD2-220 | pdf/typescript | search_symbols | FIXED | MATCH |
| PDF-TS-005 | RD2-221 | pdf/typescript | get_product_reference | FIXED | MATCH |
| PDF-TS-006 | RD2-222 | pdf/typescript | search_symbols | DISCLOSED | MATCH |
| PDF-TS-007 | RD2-223 | pdf/typescript | find_examples | FIXED | MATCH |
| PDF-TS-008 | RD2-224 | pdf/typescript | search_docs | DISCLOSED | MATCH |
| PDF-TS-010 | RD2-226 | pdf/typescript | search_symbols | DISCLOSED | MATCH |
| SLIDES-CPP-002 | RD2-228 | slides/cpp | get_symbol | DISCLOSED | MATCH |
| SLIDES-CPP-003 | RD2-229 | slides/cpp | get_symbol | DISCLOSED | MATCH |
| SLIDES-CPP-004 | RD2-230 | slides/cpp | get_product_reference | DISCLOSED | MATCH |
| SLIDES-CPP-006 | RD2-232 | slides/cpp | get_product_reference | FIXED | MATCH |
| SLIDES-CPP-007 | RD2-233 | slides/cpp | search_docs | FIXED | MATCH |
| SLIDES-JAVA-003 | RD2-237 | slides/java | find_examples | DISCLOSED | MATCH |
| SLIDES-JAVA-004 | RD2-238 | slides/java | report_index_freshness | FIXED | MATCH |
| SLIDES-JAVA-006 | RD2-240 | slides/java | get_product_reference | ACCEPTED(P3) | MATCH |
| SLIDES-JAVA-008 | RD2-242 | slides/java | find_examples | OPEN | MATCH |
| SLIDES-JAVA-009 | RD2-243 | slides/net | get_product_reference | FIXED | MATCH |
| SLIDES-NET-001 | RD2-244 | slides/net | get_product_reference | FIXED | MATCH |
| SLIDES-NET-002 | RD2-245 | slides/net | get_product_reference | FIXED | MATCH |
| SLIDES-NET-005 | RD2-248 | slides/net | find_examples | FIXED | MATCH |
| SLIDES-NET-006 | RD2-249 | slides/net | get_symbol | DISCLOSED | MATCH |
| SLIDES-NET-007 | RD2-250 | slides/net | get_symbol | DISCLOSED | MATCH |
| SLIDES-NET-008 | RD2-251 | slides/net | get_product_reference | ACCEPTED(P3) | MATCH |
| SLIDES-PY-001 | RD2-252 | slides/python | get_symbol | DISCLOSED | MATCH |
| SLIDES-PY-003 | RD2-254 | slides/python | get_symbol | FIXED | MATCH |
| SLIDES-PY-004 | RD2-255 | slides/python | find_examples | OPEN | MATCH |
| SLIDES-PY-005 | RD2-256 | slides/python | get_symbol | DISCLOSED | MATCH |
| TEX-PYTHON-001 | RD2-258 | tex/python | get_symbol | FIXED | MATCH |
| TEX-PYTHON-002 | RD2-259 | tex/python | report_index_freshness | FIXED | MATCH |
| TEX-PYTHON-005 | RD2-262 | tex/python | search_docs | FIXED | MATCH |
| TEX-PYTHON-006 | RD2-263 | tex/python | get_product_reference | FIXED | MATCH |
| WORDS-NET-002 | RD2-266 | words/net | find_examples | OPEN | MATCH |
| WORDS-NET-005 | RD2-269 | words/net | get_symbol | DISCLOSED | MATCH |
| WORDS-NET-007 | RD2-271 | words/net | search_docs | DISCLOSED | MATCH |
| WORDS-NET-009 | RD2-273 | words/net | find_examples | ACCEPTED(P3) | MATCH |
| WORDS-PY-001 | RD2-275 | words/python | find_examples | FIXED | MATCH |
| WORDS-PY-002 | RD2-276 | words/python | get_symbol | FIXED | MATCH |
| WORDS-PY-003 | RD2-277 | words/python | find_examples | FIXED | MATCH |
| WORDS-PY-004 | RD2-278 | words/python | search_symbols | DISCLOSED | MATCH |
| WORDS-PY-005 | RD2-279 | words/python | get_product_reference | FIXED | MATCH |
| WORDS-PY-008 | RD2-282 | words/python | get_symbol | DISCLOSED | MATCH |
| WORDS-PY-009 | RD2-283 | words/python | get_symbol | DISCLOSED | MATCH |
| WORDS-PY-010 | RD2-284 | words/python | find_examples | FIXED | MATCH |
