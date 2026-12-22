"""Validation rules as pure functions over already-fetched objects.

No network access here: every function takes plain dicts or strings and
raises CliError with a message naming the rule, so the rules can be unit
tested offline (tests/test_validate.py). The modules follow the nouns;
every name is importable from here.
"""

from .. import CliError
from .common import (BUILD_STATUS, MAX_ATTACHMENT_BYTES, PO_OPEN, PO_STATUS, SO_STATUS,
    STOCK_STATUS, STOCK_STATUS_TEXT, _so_text, _status_text, add_stock_status,
    batch_text, check_attachment, check_field_changes, check_location, check_notes, check_printer,
    check_quantity, not_future, parse_date, pick_label_template, resolve_bare,
    stock_status_code, unique_pks)
from .stock import (SERIAL_RANGE, check_batch_assign, check_part_for_stock,
    check_serials_free, check_stock_move, check_stock_split, check_supplier_part_assign,
    parse_serials,
    check_deletion, check_held, check_serialise, check_stock_add, check_stock_count,
    check_stock_remove, would_delete)
from .parts import (PART_COPIED, TEMPLATE_DESCRIPTION_MAX, _choices,
    _template_description, check_bom_add, check_param_set, check_part_create,
    check_part_description, check_part_ipn, check_set_testable, check_template_add,
    check_template_set, check_test_add, template_key)
from .company import (LOCATION_COPIED, PACK_RE, check_address_add, check_company_create,
    check_company_is_supplier, check_location_create, check_pack_quantity,
    check_project_create, check_supplier_part_add)
from .po import (_po_changes, check_po_add_line, check_po_complete, check_po_create,
    check_po_issue, check_po_receive, check_po_set, check_po_set_line, pick_group_owner)
from .build import (BUILD_OPEN, _passes, check_build_add_outputs, check_build_allocate,
    check_build_complete_outputs, check_build_create, check_build_finish,
    check_build_issue, check_build_open, check_build_output)
from .so import (CONCESSION_STATUSES, SHIPMENT_RECORDABLE, SO_EDITABLE, TRACKING_MAX,
    TRACKING_RE, _date_on_or_after, _not_releasable, _on_order, check_concession,
    check_shipment_check, check_shipment_notes, check_shipment_set, check_shipment_ship,
    check_so_add_line, check_so_allocate, check_so_complete, check_so_create,
    check_so_issue, check_so_set, check_tracking, shipment_state, summarise_allocations)
