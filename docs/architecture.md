# Architecture

RelayDesk keeps orchestration apart from integrations.

```text
Webhook (secret + Idempotency-Key) / manual run / dead-letter replay
               |
               v
        Workflow engine  ── retries only retryable failures (0.2s, 0.6s)
               |
   transform → ai → crm → sheets → email → chatbot
               |
   StepRun per step (attempts, duration, position)
               |
   SQLite: runs, step_runs, dead_letters, contacts, audit_events
```

Each connector returns a `ConnectorResult(ok, data, detail, retryable)`. Bad input (a contact with no email, a malformed recipient) fails once and goes to the dead-letter queue. A provider timeout is retried twice before it gets there.

A dead letter stores the payload as it was right before the failed step and that step's position. Replaying it starts a new run at that position, so the CRM upsert and the sheet row are not repeated.

Swapping a demo connector for HubSpot, SendGrid, Google Sheets or Slack means writing one class with an `execute(action, payload)` method. The engine does not change.
