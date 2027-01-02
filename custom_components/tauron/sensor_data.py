"""Values exposed by payer, invoice and usage-point sensors."""

from decimal import Decimal

from .invoice_costs import average_price


def invoice_values(invoice) -> dict:
    """Return invoice metadata and verified PDF-derived amounts."""
    if invoice is None:
        return {}
    document = invoice.document
    analysis = invoice.analysis
    costs = analysis.costs if analysis else None
    prosumer = analysis.prosumer if analysis else None
    consumption = document.consumption_kwh
    if consumption is None and prosumer:
        consumption = prosumer.imported
    start = analysis.period_start if analysis else None
    end = analysis.period_end if analysis else None
    return {
        "invoice": prosumer.gross if prosumer else document.amount_gross,
        "invoice_to_pay": prosumer.to_pay if prosumer else None,
        "invoice_deposit_used": prosumer.deposit_used if prosumer else None,
        "invoice_exported": prosumer.exported if prosumer else None,
        "invoice_number": document.number,
        "invoice_issue_date": document.issue_date,
        "invoice_due_date": document.due_date,
        "invoice_status": document.status,
        "invoice_type": document.doc_type,
        "invoice_amount_net": document.amount_net,
        "invoice_consumption": consumption,
        "invoice_period_start": start,
        "invoice_period_end": end,
        "invoice_period_days": (end - start).days + 1 if start and end else None,
        "invoice_fixed": costs.fixed if costs else None,
        "invoice_variable": costs.variable if costs else None,
        "invoice_sales": costs.sales if costs else None,
        "invoice_distribution": costs.distribution if costs else None,
        "invoice_average_price": average_price(costs, consumption),
        "invoice_vat_method": ("estimated" if costs.estimated_vat else "direct") if costs else None,
    }


def correction_values(correction) -> dict:
    """Return metadata of a correction invoice."""
    if correction is None:
        return {}
    return {
        "correction": correction.document.amount_gross,
        "correction_issue_date": correction.document.issue_date,
        "correction_number": correction.document.number,
        "correction_original_number": correction.original_number,
    }


def payer_values(data) -> dict:
    """Return payer-level balances and payment values."""
    result = {
        "balance": data.balance.total,
        "next_payment": data.payer.next_payment_amount,
        "next_payment_due": data.payer.next_payment_due,
        "open_invoice_count": data.open_invoice_count,
        "unread_message_count": data.unread_message_count,
        "open_amount": (sum((item.amount_to_pay for item in data.open_invoices), Decimal(0))
                if data.open_invoices is not None else None),
    }
    for key in ("overdue", "current", "combined"):
        breakdown = getattr(data.balance, key)
        result[key] = breakdown.total if breakdown else None
        result[f"{key}_receivable"] = breakdown.receivable if breakdown else None
        result[f"{key}_interest"] = breakdown.interest_note if breakdown else None
    return result


def point_values(data, point_number: str) -> dict:
    """Return data known to belong to one usage point."""
    point = data.points[point_number]
    result = {
        "point_number": point.number,
        "point_address": point.address,
        "point_medium": point.medium,
        "point_tariff": point.tariff,
        "point_power": point.contracted_power,
        "point_meter": point.meter_number,
    }
    result.update(invoice_values(data.point_invoices.get(point_number)))
    result.update(correction_values(data.point_corrections.get(point_number)))
    return result