# Vehicle documents and Service & maintenance (items 17, 18)

## Documents (Drivers & buses > Documents, and the Documents tab on each bus)
* Per bus: RC, insurance, permit / school bus permit, fitness certificate, PUC, road tax, and "Other" with a name.
  Each has number, issue date, expiry date (optional for RC and Other), notes and any number of pages (photos or PDF,
  up to 20, 10 MB each; photos are downscaled and re-encoded like every other upload).
* **Renew** adds the new document as the current version and keeps the old one (with its pages) as a previous
  version, viewable and downloadable. **Edit** only corrects the version shown. **Delete** removes a version entered
  by mistake; deleting the current one makes the previous version current again (rows are kept, `deleted_at`).
* Status: expired (before today), expiring (within 30 days), valid. Filters by bus, document and status.
* The dashboard "Documents expiring", the bus list's expiry columns, the daily summary page and the owner's daily
  push notification read the current versions. An approved insurance/permit/fitness/PUC expense with a new expiry
  date renews that document (it used to update columns on the bus).
* Migration `b3c6d2e8f4a9` copied every bus's old insurance/permit/fitness/PUC number and expiry into the hub
  (source "migrated"). The old columns on `buses` are left untouched and unused.
* Storage: files live in `UPLOAD_DIR/documents/` (bills and photos stay in `UPLOAD_DIR/files/`). Both are inside
  UPLOAD_DIR, so the nightly backup and the restore carry them. They are served only by `/documents/file/<id>` (and
  `/files/<id>` refuses them) to `documents.view`: superadmin and admin. The accountant and drivers are refused; there
  is no public URL. Clear transactions keeps documents; Reset everything removes them.

## Service & maintenance (Drivers & buses > Service & maintenance)
* A log per bus: date, type (regular service, repair, tyres, battery, oil change, brakes, body work, other), garage,
  odometer, work done / parts, amount, paid from (cash / bank / UPI...), bill photos or PDFs, next service due (date
  and/or km). Listed by session (by date, June to May) like expenses.
* An entry with an amount posts one approved expense (category Maintenance, source "Service",
  `expenses.service_entry_id`). Changing amount, date, bus or account reverses it and posts the corrected one;
  changing only text updates it; removing the amount or deleting the entry reverses it. A linked expense cannot be
  corrected or reversed from Expenses; it links back to its entry.
* An approved expense with a bus (for example a driver's maintenance bill) can be turned into a service entry from the
  expense page ("Make a service entry"): it is linked, not copied. Drivers keep sending bills as before.
* Next service: the bus's latest entry that sets a due date or km. Km now = the latest odometer reading (drivers'
  readings or an approved fuel fill). Shown on the page, the dashboard, the daily summary page and the push
  notification when due within 7 days or 500 km, or overdue.

## Conductors
Removed from the menu, the bus form and the bus list. The `conductors` table and `buses.conductor_id` are kept as they
were (Reset everything still clears them). `/masters/conductors` no longer exists.
