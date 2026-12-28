# Security

## Sign-in

People sign in with a username and password that an Admin creates. There is no public registration and no shared
account. The company mailbox is shared, so an email address never proves who someone is: it isn't used to sign in or to
recover an account.

| Control | How it works |
| --- | --- |
| Passwords | 12 to 128 characters, common ones refused, stored as Argon2id hashes (19 MiB, 2 passes) |
| Temporary passwords | Random, shown once to the admin, work for 24 hours, must be replaced at first sign-in |
| Two-step sign-in | Authenticator app, required for everyone. Codes can't be reused. Ten single-use recovery codes, stored hashed |
| Lockout | Five failures lock the account for 15 minutes. A higher limit applies per network address, because the office shares one |
| Error messages | The same for an unknown user, a wrong password and a locked account |
| Sessions | Random ID in a Secure, HttpOnly, SameSite=Strict cookie, stored hashed. End after 30 idle minutes or 12 hours. Two at most per person |
| Request forgery | A token on every change, plus an origin check |
| Bulk import | Refuses any file with a password column. Creates every account or none |

A role change, reset, lock, deactivation or password change ends the person's sessions. The last active Master Admin
can't be removed, and admins can't reset their own two-step sign-in. If the only admin is locked out, someone with
server access runs `python -m app.cli recover-admin --username NAME`.

The web interface keeps nothing in browser storage.

## Access

| Role | Can see and do |
| --- | --- |
| Employee | Own submissions, orders given to them, own exceptions, results and activity |
| Admin | Everything: all orders, users, reports, configuration, mappings and the activity log. Master Admin accounts are view-only |
| Master Admin | Everything, including Admins and other Master Admins |

The server checks access on every request and filters every order query (`services/orders.py: scope`). Someone else's
order returns "not found".

### Why Master Admin accounts are protected

An Admin who could reset a Master Admin's password or two-step sign-in could sign in as that person. So an Admin can't
edit, reset, lock, unlock, deactivate, delete or sign out a Master Admin, and can't make anyone a Master Admin, by
import either. `services/users.py` checks the person's role and the account's current role on every request, and
refused attempts go in the activity log. Nobody can change their own role, or lock, deactivate or delete themselves.

### Deleting an account

Deleting closes the account for good. The password, authenticator and recovery codes are erased, the person is signed
out, and the username is never used again. Name, orders and history stay, because past orders must show who did what.
A reason is required, and unfinished orders go to someone else first. Only a Master Admin can restore the account, with
a new temporary password. Deactivating is for a temporary stop.

New roles are permission sets in `core/permissions.py`.

## Audit log

Sign-ins, account changes, submissions, corrections, exports, opened documents and settings are recorded with who,
what, when and network address. The code refuses fields named like a password, code or token. A database trigger blocks
edits and deletions by the application. A database owner could still remove the trigger, so production should also copy
the log to separate storage.

## Documents

Uploaded files are untrusted.

| Control | How it works |
| --- | --- |
| Size | Refused before it is read: over 26 MB for uploads, over 2 MB elsewhere, or without a stated length. Uploads need a sign-in first |
| Amount | A person can have 200 uploaded files that aren't submitted yet |
| Type | Checked by content, not by name. Archives and page counts are limited, and XML is parsed safely |
| Malware | Scanned by ClamAV when `IOP_MALWARE_SCANNER` is set. If the scanner doesn't answer, uploads are refused. **Off until a scanner is running** |
| Reading | In a separate process without keys, with limits on time (60 s), processor time and memory (1 GB). A hostile file can only make its own reading fail |
| Showing | Originals are sent as downloads. The browser shows only PDFs and images |

## Outside services

Keys come from the server's settings, and never appear in the web interface or the log. Text in a PO is treated as data:
it can't change a Business Central search, and an AI answer is used only where the document says the same. Events to Power
Automate leave out addresses, emails and document text. See [connections.md](connections.md).

## Review of December 24, 2026

A review of the whole code by its author (Claude), with automated checks. It doesn't replace an independent test.

| Found | Now |
| --- | --- |
| With 50 people at once the application stopped responding, because requests waited for each other's database connections | Requests in progress are limited to what the database connections allow. Tested with 200 at once |
| A text file with thousands of blank lines kept a worker busy for minutes | Long gaps are shortened first |
| Customer files were read inside the program that holds the keys | Separate process without keys |
| Uploaded files weren't scanned for malware | ClamAV connection, tested with a real scanner and a harmless test file |
| Large requests were read before checking size or sign-in | Checked first |
| Unlimited uploads could fill the storage | Limit per person |
| One upload could hold up everyone else's requests | Handled in the background |
| The application's database login owned the tables, so it could have changed the history | `grant-login` makes a login that can only add to the history |
| Build steps used outside actions by a changeable name | Fixed to exact versions. Library checks run on every change |

Also checked: every address refuses people who aren't signed in, employees can use only the listed addresses, and other
people's orders return "not found". `tests/test_protection.py` repeats these checks. The deployed libraries had no known
weaknesses (pip-audit, pnpm audit). Pillow, used only by tests, has one without a fix (CVE-2026-137940, a possible crash
in a function that isn't used).

**Known limit:** anyone who can reach the sign-in page and knows a username can lock that account for 15 minutes by
entering wrong passwords. Allowing access only from the office or a VPN prevents this.

## Before production

- [ ] Decide the open points in [decisions.md](decisions.md)
- [ ] Independent security review and penetration test
- [ ] A running ClamAV scanner with a daily updated virus list
- [ ] Access only from the office network or a VPN (see below)
- [ ] Hosted load test (see [load-test.md](load-test.md))
- [ ] Keys in Azure Key Vault, with a rotation plan. Changing `IOP_MFA_ENCRYPTION_KEY` makes everyone set up two-step sign-in again
- [ ] Separate database logins for the application and for updates (`grant-login`, see [deployment.md](deployment.md))
- [ ] Copies of the audit log outside the database
- [ ] Shared request limits. They are counted per API process today, though sign-in lockout is shared
- [ ] GitHub organization: required two-factor authentication, protected `main`, secret scanning

Password storage follows the [OWASP guidance](https://cheatsheetseries.owasp.org/cheatsheets/Password_Storage_Cheat_Sheet.html).
The list of common passwords comes from [SecLists](https://github.com/danielmiessler/SecLists) (MIT license).
