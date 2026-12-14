"""Checks that the Dataverse definitions match the plan's Global Constraints and schema."""
from setup import dataverse_setup as ds


def test_thresholds_have_plan_defaults():
    defaults = {v.name: v.default for v in ds.ENV_VARS if v.default is not None}
    assert defaults == {
        "MinConfidence": "0.8",
        "PriceTolerancePct": "2",
        "DuplicateWindowDays": "30",
        "GstRate": "0.1",
        "GstRoundingTolerance": "0.05",
        "ApproverLimit": "5000",
        "DefaultPaymentDays": "14", "ReminderHours": "24",
        "EscalationHours": "48",
        "DemoMode": "no",
    }


def test_tenant_values_come_from_env_file_and_have_no_default():
    by_name = {v.name: v for v in ds.ENV_VARS}
    for name in ["ApApproverEmail", "FinanceManagerEmail", "SharedMailbox", "SupplierInbox",
                 "TeamId", "ChannelId", "SiteUrl", "DiEndpoint", "DiKey", "FuncUrl", "FuncKey"]:
        assert by_name[name].default is None, name
        assert by_name[name].env_key, name


def test_env_var_schema_names_use_publisher_prefix():
    assert all(v.schema_name == f"zhisong_{v.name}" for v in ds.ENV_VARS)


def test_choice_values_use_publisher_option_prefix():
    options = ds.choice_options(["Received", "Validated"])
    assert [o["Value"] for o in options] == [999990000, 999990001]
    assert options[1]["Label"]["LocalizedLabels"][0]["Label"] == "Validated"


def test_invoice_status_choices_match_plan():
    assert ds.INVOICE_STATUS == ["Received", "Validated", "Awaiting approval", "Approved",
                                 "Rejected", "Posted", "Write-back failed", "Query sent"]


def test_decision_steps_match_plan():
    assert ds.DECISION_STEPS == ["Extracted", "Validated", "Approval requested", "Reminder",
                                 "Escalated", "Approved", "Rejected", "Query drafted",
                                 "Email sent", "Posted", "Write-back failed", "Duplicate rejected",
                                 "Corrected", "Query requested"]


def test_invoice_table_has_plan_columns():
    names = {c.logical_name for c in ds.INVOICE_COLUMNS}
    assert names == {
        "zhisong_suppliername", "zhisong_suppliertaxnumber", "zhisong_invoicenumber",
        "zhisong_invoicedate", "zhisong_ponumber", "zhisong_subtotal", "zhisong_gst",
        "zhisong_total", "zhisong_status", "zhisong_minconfidence", "zhisong_extractedjson",
        "zhisong_xerobillid", "zhisong_pdfurl", "zhisong_idempotencykey", "zhisong_approverlevel",
        "zhisong_intakekey",
    }


def test_decision_log_has_plan_columns():
    names = {c.logical_name for c in ds.DECISION_LOG_COLUMNS}
    assert names == {
        "zhisong_step", "zhisong_outcome", "zhisong_reasoncodes", "zhisong_actor",
        "zhisong_comment", "zhisong_changes", "zhisong_httpstatus", "zhisong_attempts",
        "zhisong_idempotencykey", "zhisong_payload",
    }


def test_column_payloads_have_metadata_types():
    by_name = {c.logical_name: ds.column_payload(c) for c in ds.INVOICE_COLUMNS}
    assert by_name["zhisong_total"]["@odata.type"] == "Microsoft.Dynamics.CRM.DecimalAttributeMetadata"
    assert by_name["zhisong_total"]["Precision"] == 2
    assert by_name["zhisong_invoicedate"]["Format"] == "DateOnly"
    assert by_name["zhisong_status"]["OptionSet"]["Options"][0]["Value"] == 999990000
    assert by_name["zhisong_extractedjson"]["@odata.type"] == "Microsoft.Dynamics.CRM.MemoAttributeMetadata"
    assert by_name["zhisong_suppliername"]["SchemaName"] == "zhisong_SupplierName"


def test_row_identity_is_the_intake_key_not_the_duplicate_key():
    """A re-sent invoice (T3) has the same duplicate key as T1 but must get its own row."""
    assert ds.ALTERNATE_KEY["KeyAttributes"] == ["zhisong_intakekey"]
    cols = {c.logical_name: c for c in ds.INVOICE_COLUMNS}
    assert "zhisong_idempotencykey" in cols
    assert cols["zhisong_intakekey"].max_length <= 450  # longest text SQL can index


class EmptyEnvironment:
    """An environment in which nothing of the demo exists yet."""

    def __init__(self):
        self.calls = []

    def get_all(self, path):
        if path.startswith("publishers") and any(p == "publishers" for _, p, _ in self.calls):
            return [{"publisherid": "new-id"}]
        if path.startswith("environmentvariabledefinitions"):
            return [{"environmentvariabledefinitionid": "def-id"}]
        return []

    def call(self, method, path, body=None, solution=False):
        self.calls.append((method, path, body))


def test_the_publisher_is_created_when_it_is_missing():
    dv = EmptyEnvironment()
    ds.ensure_solution(dv)
    (_, first, publisher), (_, second, solution) = dv.calls
    assert (first, second) == ("publishers", "solutions")
    assert (publisher["uniquename"], publisher["customizationprefix"], publisher["customizationoptionvalueprefix"]) == (
        ds.PUBLISHER, ds.PREFIX, ds.OPTION_PREFIX)
    assert solution["publisherid@odata.bind"] == "/publishers(new-id)"


def test_demo_mode_is_only_turned_on_when_asked_for():
    def values(**options):
        dv = EmptyEnvironment()
        ds.ensure_env_vars(dv, {}, **options)
        return {b["schemaname"]: b["value"] for _, p, b in dv.calls if p == "environmentvariablevalues"}
    assert values() == {}
    assert values(demo_mode=True) == {"zhisong_DemoMode_value": "yes"}
