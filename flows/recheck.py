"""AP - Check again: when somebody sets an invoice back to Received, run the checks again.

The approval flow does this after a correction; an administrator can do it by hand in the table.
It is a flow of its own because two flows that call each other cannot be installed in a new environment:
each one would need the other to be published first.
"""
from __future__ import annotations

from flows import validation
from flows.common import DATAVERSE, clientdata, connector, run_child, status

NAME = "AP - Check again"
DESCRIPTION = "Runs the invoice checks again when an invoice's status is set back to Received."
UPDATED, WHOLE_ORGANIZATION = 3, 4


def build() -> dict:
    trigger = connector(DATAVERSE, "SubscribeWebhookTrigger", {
        "subscriptionRequest/message": UPDATED, "subscriptionRequest/entityname": "zhisong_invoice",
        "subscriptionRequest/scope": WHOLE_ORGANIZATION, "subscriptionRequest/filteringattributes": "zhisong_status",
        "subscriptionRequest/filterexpression": f"zhisong_status eq {status('Received')}"})
    del trigger["runAfter"]
    actions = {"Check_the_invoice_again": run_child(validation.FLOW_ID, "@triggerOutputs()?['body/zhisong_invoiceid']")}
    return clientdata({"When_set_back_to_Received": {**trigger, "type": "OpenApiConnectionWebhook"}}, actions, [DATAVERSE], [])
