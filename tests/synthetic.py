"""Synthetic crash report generator for a completely different app."""

from __future__ import annotations

import random
import uuid
from dataclasses import dataclass

APP_PACKAGE = "io.aurora.billing"


@dataclass(frozen=True)
class SyntheticIssueSpec:
    true_id: str
    exc_type: str
    message_template: str  # empty string means no message
    frames: tuple[str, ...]  # app frames (full symbol)
    wrapped: bool = False
    renamed_frames: tuple[str, ...] | None = None  # refactor in later release


SPECS: tuple[SyntheticIssueSpec, ...] = (
    SyntheticIssueSpec(
        true_id="bill-01",
        exc_type="io.aurora.billing.PaymentDeclinedException",
        message_template="Card charge failed for invoice {num} (ref {uuid})",
        frames=(
            f"{APP_PACKAGE}.gateway.StripeClient.charge",
            f"{APP_PACKAGE}.checkout.CheckoutService.submit",
            f"{APP_PACKAGE}.api.BillingController.pay",
        ),
    ),
    SyntheticIssueSpec(
        true_id="bill-02",
        exc_type="io.aurora.billing.LedgerMismatchError",
        message_template="Expected balance {num} but got {num}",
        frames=(
            f"{APP_PACKAGE}.ledger.LedgerVerifier.check",
            f"{APP_PACKAGE}.ledger.LedgerService.closePeriod",
            f"{APP_PACKAGE}.jobs.NightlyAuditJob.run",
        ),
        renamed_frames=(
            f"{APP_PACKAGE}.ledger.BalanceAuditor.verify",
            f"{APP_PACKAGE}.ledger.LedgerService.closePeriod",
            f"{APP_PACKAGE}.jobs.NightlyAuditJob.run",
        ),
    ),
    SyntheticIssueSpec(
        true_id="bill-03",
        exc_type="java.sql.SQLException",
        message_template="Connection pool exhausted after {num}ms",
        frames=(
            f"{APP_PACKAGE}.db.InvoiceRepository.findPending",
            f"{APP_PACKAGE}.jobs.RetryDunningJob.execute",
        ),
        wrapped=True,
    ),
    SyntheticIssueSpec(
        true_id="bill-04",
        exc_type="java.lang.NullPointerException",
        message_template="",  # no message
        frames=(
            f"{APP_PACKAGE}.tax.TaxCalculator.rateForRegion",
            f"{APP_PACKAGE}.checkout.CartPricer.total",
        ),
    ),
    SyntheticIssueSpec(
        true_id="bill-05",
        exc_type="java.io.IOException",
        message_template="Webhook POST https://hooks.aurora.example/v1/events/{num} timed out",
        frames=(
            f"{APP_PACKAGE}.webhook.WebhookDispatcher.send",
            f"{APP_PACKAGE}.events.EventBus.publish",
        ),
        wrapped=True,
    ),
    SyntheticIssueSpec(
        true_id="bill-06",
        exc_type="java.lang.IllegalStateException",
        message_template="Subscription {uuid} already cancelled",
        frames=(
            f"{APP_PACKAGE}.subs.SubscriptionStore.cancel",
            f"{APP_PACKAGE}.subs.SubscriptionService$cancelAsync$1.invoke",
        ),
        renamed_frames=(
            f"{APP_PACKAGE}.subs.SubscriptionRepository.markCancelled",
            f"{APP_PACKAGE}.subs.SubscriptionService$cancelAsync$2.invoke",
        ),
    ),
)


def _format_stack(spec: SyntheticIssueSpec, rng: random.Random, *, use_renamed: bool) -> str:
    frames = spec.renamed_frames if (use_renamed and spec.renamed_frames) else spec.frames
    msg = spec.message_template.format(
        num=rng.randint(10, 99999),
        uuid=str(uuid.UUID(int=rng.getrandbits(128))),
    )
    exc_line = f"{spec.exc_type}: {msg}" if msg else spec.exc_type
    lines = [exc_line]
    for sym in frames:
        cls = sym.rsplit(".", 2)[-2].split("$")[0]
        lines.append(f"\tat {sym}({cls}.java:{rng.randint(10, 400)})")
    lines.append("\tat java.util.concurrent.ThreadPoolExecutor.runWorker(ThreadPoolExecutor.java:1144)")
    body = "\n".join(lines)
    if spec.wrapped:
        return (
            "java.lang.RuntimeException: Request failed\n"
            "\tat java.lang.reflect.Method.invoke(Native Method)\n"
            f"Caused by: {body}"
        )
    return body


def generate_synthetic_app_text(
    *,
    reports_per_issue: int = 12,
    seed: int = 123,
) -> tuple[str, dict[str, str]]:
    """Return ``(raw_report_text, {report_id: true_issue_id})`` for a non-driftwood app."""
    rng = random.Random(seed)
    blocks: list[str] = []
    truth: dict[str, str] = {}
    counter = 1

    for spec in SPECS:
        for i in range(reports_per_issue):
            rid = f"syn_{counter:05d}"
            counter += 1
            use_renamed = i >= (reports_per_issue // 2)
            release = "2.1.0" if use_renamed else "2.0.0"
            day = 1 + (i % 20)
            stack = _format_stack(spec, rng, use_renamed=use_renamed)
            blocks.append(
                "\n".join(
                    [
                        f"=== report {rid} ===",
                        f"time: 2026-10-{day:02d}T12:{i % 60:02d}:00Z",
                        f"release: {release}",
                        f"user: acct_{rng.randint(1, 50)}",
                        "device: Linux-x86_64 (JDK 21)",
                        "crashed: yes",
                        "",
                        stack,
                        "",
                    ]
                )
            )
            truth[rid] = spec.true_id

    return "\n".join(blocks), truth
