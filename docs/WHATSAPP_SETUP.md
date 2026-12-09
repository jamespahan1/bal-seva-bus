# WhatsApp setup (official Meta WhatsApp Cloud API)

The app sends WhatsApp messages only through Meta's official **WhatsApp Cloud API**, using templates that Meta has approved. Nothing unofficial is used: no WhatsApp Web automation and no third-party scraping.

Until the steps below are done, the WhatsApp screens say **"not set up"** and nothing is sent. The manual **"Share via WhatsApp"** links still work: they open WhatsApp on your own phone with the text filled in.

## What you need
- A **Facebook account** for the owner. It is used to log in to Meta Business.
- A **business phone number** that will become the school's WhatsApp sender. It must be able to receive an SMS or a call for verification, and it must **not** be registered on the WhatsApp or WhatsApp Business app (or you must delete that account first).
- The school's legal name, address and website or a public page, for **business verification**.
- A **payment card**. Meta charges per conversation for business-initiated (template) messages.
- The app running on its public HTTPS domain (deployment milestone), so Meta can reach the webhook.

## Step by step
1. **Meta Business portfolio.** Go to business.facebook.com, create a portfolio for "Bal Seva Transport Services", then complete **Business verification** under Settings → Security Center. Verification can take a few days.
2. **Create an app.** Go to developers.facebook.com → My Apps → Create App → type **Business**, and link it to the portfolio.
3. **Add WhatsApp.** In the app, add the **WhatsApp** product. Under WhatsApp → API Setup → **Add phone number**, enter the business number, verify it by SMS or call, and set the **display name** ("Bal Seva Transport"). Meta reviews the display name.
4. **Note two IDs.** On WhatsApp → API Setup, copy the **Phone number ID** and the **WhatsApp Business Account ID**.
5. **Permanent access token.**
   - In Business Settings → Users → **System users**, add a system user with the Admin role.
   - Assign it the app and the WhatsApp account with full control.
   - **Generate token** with the permissions `whatsapp_business_messaging` and `whatsapp_business_management`, and set it to never expire.
   - Copy the token now: it is shown only once.
6. **App secret.** In the app, under Settings → Basic → **App secret** → Show, copy it. The app uses it to check that webhook calls really come from Meta.
7. **Verify token.** Make up a long random string, for example from `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
8. **Server settings.** Put the values in the server's `.env`, then restart the app and the worker:
   ```
   WHATSAPP_TOKEN=<permanent system-user token>
   WHATSAPP_PHONE_NUMBER_ID=<phone number id>
   WHATSAPP_BUSINESS_ACCOUNT_ID=<WABA id>
   WHATSAPP_APP_SECRET=<app secret>
   WHATSAPP_VERIFY_TOKEN=<your random string>
   ```
9. **Webhook.**
   - In the app, under WhatsApp → Configuration → Webhook → Edit, set the **Callback URL** to `https://<your-domain>/webhooks/whatsapp` and the **Verify token** to the value from step 7.
   - Click Verify and save, then **subscribe** to the `messages` field.
   - The webhook delivers sent, delivered, read and failed statuses, and parents' replies. A reply of STOP opts the parent out; START opts them back in.
10. **Payment method.** In WhatsApp Manager → Overview, add the payment method. Without it, template messages fail.
11. **Submit the templates.**
    - In WhatsApp Manager → Message templates → Create, choose category **Utility**, language **English**, and paste each body exactly as shown below.
    - Give each one the suggested name, or any name you then enter in the app.
    - Add sample values for each `{{n}}` variable, using the samples below.
    - Approval usually takes minutes to a day.
12. **Map the templates in the app.** Go to *WhatsApp → Templates*, enter each approved template name and language code (`en`), keep it switched **On**, and Save. Each card shows a preview.
13. **Start the worker.** Messages are queued, and the worker sends them with rate limiting and retries:
    ```
    flask run-worker            # long-running; in Docker add a second service running this command
    flask run-worker --once     # or run from cron every minute
    ```
14. **Test.**
    - Open a student whose parent phone is your own mobile, then click **Fee reminder** on the student page.
    - Check *WhatsApp → Message history*: the status should go queued → sent → delivered → read.

## Templates to submit (category: Utility, language: English)

### Monthly fee reminder
- Suggested name: `bus_fee_reminder`
- Body:

```
Dear {{1}}, this is a reminder that the school bus fee for {{2}} of Rs {{3}} is due by {{4}}. Please ignore if already paid. - Bal Seva Transport
```
- Variables: {{1}} = parent name; {{2}} = student name; {{3}} = amount due (as of today); {{4}} = due date
- Sample values: {{1}} = Mr. Sharma; {{2}} = Aarav Sharma; {{3}} = 1,500; {{4}} = 10 Dec 2026

### Outstanding fee notification
- Suggested name: `bus_fee_outstanding`
- Body:

```
Dear {{1}}, our records show an outstanding school bus fee of Rs {{2}} for {{3}} (months: {{4}}). Please clear it at the earliest. - Bal Seva Transport
```
- Variables: {{1}} = parent name; {{2}} = amount due (as of today); {{3}} = student name; {{4}} = months pending
- Sample values: {{1}} = Mr. Sharma; {{2}} = 3,000; {{3}} = Aarav Sharma; {{4}} = Oct '26, Nov '26

### Payment confirmation
- Suggested name: `bus_fee_payment_received`
- Body:

```
Dear {{1}}, we have received Rs {{2}} for {{3}}'s school bus fee. Receipt no {{4}}, paid on {{5}}. Thank you. - Bal Seva Transport
```
- Variables: {{1}} = parent name; {{2}} = amount paid; {{3}} = student name; {{4}} = receipt no; {{5}} = payment date and mode
- Sample values: {{1}} = Mr. Sharma; {{2}} = 1,500; {{3}} = Aarav Sharma; {{4}} = BS/2026-27/00123; {{5}} = 12 Nov 2026 (UPI)

### Receipt sharing (PDF)
- Suggested name: `bus_fee_receipt`
- Header: **Document** (the app attaches the receipt PDF; upload any sample PDF when submitting)
- Body:

```
Dear {{1}}, please find attached the bus fee receipt {{2}} for {{3}} (Rs {{4}}). - Bal Seva Transport
```
- Variables: {{1}} = parent name; {{2}} = receipt no; {{3}} = student name; {{4}} = amount paid
- Sample values: {{1}} = Mr. Sharma; {{2}} = BS/2026-27/00123; {{3}} = Aarav Sharma; {{4}} = 1,500

### Transport announcement
- Suggested name: `bus_transport_update`
- Body:

```
Dear {{1}}, transport update from Bal Seva: {{2}}
```
- Variables: {{1}} = parent name; {{2}} = announcement text
- Sample values: {{1}} = Mr. Sharma; {{2}} = Bus 2 will run 15 minutes late tomorrow because of road work.

### Daily summary to the owner
Suggested name: `bus_daily_summary`. Sent once a day to the owner's own mobile (Settings > Daily summary), never to parents.

```
Bal Seva daily summary for {{1}}

Collected: {{2}}
Outstanding: {{3}}
To approve: {{4}}

Buses: {{5}}

- Bal Seva Transport
```
- Variables: {{1}} = date; {{2}} = collected with the cash / UPI / bank split; {{3}} = outstanding total; {{4}} = approvals waiting; {{5}} = per bus: collected, fuel, km, km per litre
- Sample values: {{1}} = Fri, 23 Oct 2026; {{2}} = Rs 10,800 from 6 receipts (Cash Rs 0, UPI Rs 10,800, Bank Rs 0); {{3}} = Rs 2,83,550; {{4}} = nothing; {{5}} = Bus 1: Rs 10,800 (6), fuel 40 L Rs 3,600, 85 km, 7.10 km/l | Bus 2: Rs 0, no fuel, km no reading, km/l no reading
- Meta does not allow line breaks inside a variable, so the buses come on one line separated by " | ".
- The owner's number must be a normal WhatsApp number that is **not** the business number the app sends from.
- `flask run-worker` sends it at the time set in Settings (default 20:00 India time); Settings shows the last run. `flask daily-summary --print` shows the message without sending.

## How sending works
- **Phone numbers:**
  - Parent phones are normalised to Indian E.164 (`+91XXXXXXXXXX`).
  - Students without a valid 10-digit Indian mobile are **skipped** and listed as "not sent: no phone".
  - The same happens for parents who replied STOP ("opted out") and, for reminders, for students with nothing due ("nothing due").
- **Amounts:** "Amount due" always means **as of today**; future months are never included.
- **Retries:** failed sends with temporary errors (rate limit, 5xx, network) are retried with backoff. Permanent errors mark the message *failed*, with Meta's error text in the history.
- **Rate limit:** about 5 messages per second, set by `WHATSAPP_RATE_PER_SEC`.
- **Manual sharing:** the "Share via WhatsApp (manual)" button uses the official `wa.me` click-to-chat link. You send the message yourself from your own WhatsApp; it is not recorded as an API message.

## Costs
Meta charges per template message, at rates for India that differ by category (utility is the cheaper category). Check WhatsApp Manager → Insights for current prices. Replies from parents within 24 hours are free to receive.

