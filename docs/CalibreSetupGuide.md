# Calibre-Web Automated Setup
Access it at `https://<your-domain>/calibre`

## First Login
Log in with `admin` / `admin123`, then change the password.

## CWA Settings
- Under **CWA Auto-Convert - Retained Formats**, tick **PDF** to keep the original beside the converted EPUB

## Adding Books
Add book sources by running `env-setup.sh`. A directory under a share folder will suffice. New books are copied in from sources automatically.

# Adding Users
As admin:
Settings → Add new user. 
- Permissions: **Allow Download**, **Allow Change Password**, **Allow View**, **Allow Show Book Lists**, **Allow Show Downloaded Books**

# Connecting with an E-Reader Client
Add an OPDS catalog with the URL `https://<your-domain>/calibre/opds` and your Calibre-Web login.

KOReader can also sync reading progress, using the custom server `https://<your-domain>/calibre/kosync`.

# PDFs from Readeck
Import PDF links saved in Readeck as books.

1. In Readeck, create an API token with read **and write** access to bookmarks
2. Run `env-setup.sh` and enable "Readeck PDFs for Calibre-Web Automated"

Handled bookmarks are labelled `pdf-sent`, `pdf-skipped` or `pdf-failed`. Remove the label to try again.

## Syncing the PDFs to KOReader
1. In CWA, make a **magic** shelf for the tag `pdf`
2. In KOReader, add an OPDS catalog with the URL `https://<your-domain>/calibre/opds/magicshelf/<id>` (the id is in the shelf's HTTP address)
3. Long-press the catalog → **Set sync folder**, then **Sync**. In the catalog list's menu, set the file types to sync to `epub` and `pdf`.
