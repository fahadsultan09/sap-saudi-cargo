# Test invoices

All data is fictional. Restart the app, upload a file, and give the first approval so the verifier runs.
"Manual review" appears on every invoice, including clean ones.

## A. Supplier lookup (no PO, so "PO number missing" is normal)

| File | Expected supplier result |
|---|---|
| A_01_id_and_iban_pass | Passes |
| A_02_id_with_wrong_iban_fail | Fails: IBAN not the supplier's |
| A_03_unknown_id_fail | Fails: supplier ID not in SAP |
| A_04_id_without_iban_warning | Warning: bank account not verified |
| A_05_vat_iban_name_pass | Passes |
| A_06_vat_iban_other_name_warning | Warning: name differs |
| A_07_vat_with_wrong_iban_fail | Fails: wrong IBAN |
| A_08_shared_vat_review | Waits: two suppliers share the VAT number |
| A_09_iban_only_pass | Passes |
| A_10_name_and_address_warning | Warning: name and address only |
| A_11_blocked_supplier_review | Waits: supplier blocked |
| A_12_no_match_review | Waits: no matching supplier |

## B. Goods receipt and price (PO 4500009100: 500 ordered, 250 received, price 10)

| File | Expected |
|---|---|
| B_GRN-TEST-01_250_units | Passes |
| B_GRN-TEST-02_250_units | Passes on upload. Fails only once 01 has final approval |
| B_GRN-TEST-03_300_units | Fails: more billed than received |
| B_GRN-TEST-04_price_above_po | Fails: unit price above the PO |

## C. Service entry sheet

| File | Expected |
|---|---|
| C_SES-TEST-01_accepted_sheet | Passes |
| C_SES-TEST-02_above_sheet_value | Fails: above the sheet value |
| C_SES-TEST-03_sheet_not_accepted | Fails: sheet not accepted |
| C_SES-TEST-04_unknown_sheet | Fails: sheet not found |
| C_SES-TEST-05_no_sheet_quoted | Passes with the PO's accepted sheet |
| C_SES-TEST-06_po_without_sheet | Fails: no service entry sheet |

## D. Purchase order

| File | Expected |
|---|---|
| D01_po_not_found | Fails: PO not in SAP |
| D02_po_deleted | Fails: PO deleted |
| D03_po_not_released | Checks pass, case held: PO not released |
| D04_po_of_another_supplier | Fails: supplier differs from the PO |
| D05_wrong_currency | Fails: currency differs |
| D06_line_not_on_po | Fails: a line is not on the PO |
| D07_above_po_value | Fails: above the PO value and the received quantity |
| D08_no_goods_receipt | Fails: nothing received |
| D09_goods_already_invoiced_in_sap | Fails: already invoiced |
| D10_goods_returned | Fails: the goods were returned |

## E. Amounts, duplicate, missing data

| File | Expected |
|---|---|
| E01_total_does_not_add_up | Blocked: net plus VAT is not the total |
| E02_lines_do_not_sum_to_net | Blocked: lines do not sum to net |
| E03_duplicate_in_sap | Waits: possible duplicate |
| E04_no_line_items | Blocked: no line items |
| E05_no_invoice_number | Header fields flagged: invoice number missing |

## F. No PO on the invoice

| File | Expected |
|---|---|
| F01_no_po_found_in_history | PO 4500009306 found in SAP history and used |
| F02_no_po_one_candidate | PO 4500009307 found for the supplier and used |
| F03_no_po_several_candidates | No PO chosen: a person selects |
| F04_no_po_no_candidate | No PO found: non-PO policy unknown |

## G. Document type

| File | Expected |
|---|---|
| G01_credit_note | Read as a credit note |
| G02_delivery_note_not_an_invoice | Not treated as an invoice |

## Not covered

- Company code mismatch: the current setting skips this check.
- Supplier contact lookup and "non-PO allowed" suppliers: not implemented.
- Unreadable or scanned-image files, and SAP being unavailable.
- Final approval and the re-check at approval: manual review prevents it in the app.
