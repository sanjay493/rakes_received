"""Downloads the three FOIS portal reports behind the rake position: outstanding indents (ODR), GPWIS
demand and rake allotment. Nothing here knows about Flask or the database. The portal is asked through
a fetcher called as fetch(page, form), so tests can pass a fake one."""
import ssl
import time
import urllib.parse
import urllib.request
from datetime import timedelta
from html.parser import HTMLParser

PORTAL = "https://www.fois.indianrail.gov.in/FOISWebPortal/"
# Python's default cipher list leaves this out, which fails the portal's TLS handshake.
LEGACY_CIPHER = "AES128-GCM-SHA256"
TIMEOUT_SECONDS = 60
# The portal often answers "unable to process your request currently" and then works moments later.
RETRY_DELAYS_SECONDS = (5, 10, 20)
DIVISION = "CKP"
ZONE = "SE"
ODR_CAPTCHA = "7d47p"  # A fixed value; FOIS may start rejecting it

# Report -> (name shown on the page, cells in a data row)
REPORTS = {"odr": ("Outstanding indents", 23), "gpwis": ("GPWIS demand", 12), "allot": ("Rake allotment", 17)}


class FoisError(Exception):
    """A report could not be downloaded. The message is shown on the page."""


class PortalBusy(FoisError):
    """The portal answered with its temporary "please try after some time" page."""


def report_request(key, today):
    """The portal page and form of a report."""
    if key == "odr":
        return "FWP_RakeOtsg", {"Qry": "ODR_RK_OTSG", "Zone": ZONE, "captchaText": ODR_CAPTCHA}
    form = {"txtDvsn": DIVISION, "txtClst": "", "txtSttn": "", "hidreset": "A"}
    if key == "gpwis":
        return "FWP_RASIOSttnWiseOtsgDmndN", form
    return "FWP_RASIORakeAlotmentN", {
        **form, "inptradio": "A", "Cday": today.strftime("%d-%m-%Y"),
        "NextScndday": (today + timedelta(days=1)).strftime("%d-%m-%Y"),
    }


def ssl_context():
    """Python's default TLS settings, certificate checks included, plus the one older cipher."""
    context = ssl.create_default_context()
    context.set_ciphers(":".join(cipher["name"] for cipher in context.get_ciphers()) + ":" + LEGACY_CIPHER)
    return context


def post(page, form):
    request = urllib.request.Request(PORTAL + page, data=urllib.parse.urlencode(form).encode())
    with urllib.request.urlopen(request, timeout=TIMEOUT_SECONDS, context=ssl_context()) as response:
        return response.read().decode("utf-8", "replace")


class PageReader(HTMLParser):
    """Collects each table's data rows (rows with a td) and the text of the portal's error box.
    A table that holds other tables is only layout, so its rows are left out."""

    def __init__(self):
        super().__init__()
        self.tables = []
        self.open = []
        self.error = None
        self._error_tag = None

    def handle_starttag(self, tag, attrs):
        if dict(attrs).get("id") == "ErrMsg" and self.error is None:
            self.error, self._error_tag = "", tag
        if tag == "table":
            if self.open:
                self.open[-1]["layout"] = True
            table = {"rows": [], "row": None, "has_td": False, "cell": None, "layout": False}
            self.tables.append(table)
            self.open.append(table)
        elif self.open and tag == "tr":
            self._end_row(self.open[-1])
            self.open[-1]["row"] = []
        elif self.open and tag in ("td", "th"):
            table = self.open[-1]
            self._end_cell(table)
            if table["row"] is None:
                table["row"] = []
            table["cell"] = []
            table["has_td"] = table["has_td"] or tag == "td"

    def handle_endtag(self, tag):
        if tag == self._error_tag:
            self._error_tag = None
        if not self.open:
            return
        if tag == "table":
            self._end_row(self.open.pop())
        elif tag == "tr":
            self._end_row(self.open[-1])
        elif tag in ("td", "th"):
            self._end_cell(self.open[-1])

    def handle_data(self, data):
        if self._error_tag:
            self.error += data
        if self.open and self.open[-1]["cell"] is not None:
            self.open[-1]["cell"].append(data)

    @staticmethod
    def _end_cell(table):
        if table["cell"] is not None:
            table["row"].append(" ".join("".join(table["cell"]).split()))
            table["cell"] = None

    def _end_row(self, table):
        self._end_cell(table)
        if table["row"] and table["has_td"]:
            table["rows"].append(table["row"])
        table["row"], table["has_td"] = None, False


def read_page(html, width):
    """The data rows of the page's longest table that have the report's number of cells."""
    reader = PageReader()
    reader.feed(html)
    reader.close()
    if reader.error is not None:
        message = " ".join(reader.error.split())
        if "TRY AFTER SOME TIME" in message.upper():
            raise PortalBusy("FOIS is busy: " + message)
        raise FoisError("FOIS returned an error: " + message)
    tables = [table["rows"] for table in reader.tables if not table["layout"]]
    rows = [row for row in max(tables, key=len, default=[]) if len(row) == width]
    if not rows:
        raise FoisError("FOIS sent no report. It rejected the request or changed the page.")
    return rows


def fetch_report(key, today, fetch=post, sleep=time.sleep):
    """One report's rows, trying again while the portal says it is busy."""
    page, form = report_request(key, today)
    for delay in (*RETRY_DELAYS_SECONDS, None):
        try:
            return read_page(fetch(page, form), REPORTS[key][1])
        except PortalBusy:
            if delay is None:
                raise
            sleep(delay)
        except FoisError as error:
            if key == "odr":
                raise FoisError(f"{error} It may no longer accept the fixed CAPTCHA value.") from error
            raise
        except (OSError, ValueError) as error:  # URLError, TLS errors and timeouts are all OSErrors
            raise FoisError(f"Could not reach FOIS: {getattr(error, 'reason', None) or error}") from error


def fetch_all(today, progress=lambda name: None, fetch=post, sleep=time.sleep):
    """{report: rows} of all three. They only make sense together, so one failure fails the lot."""
    reports = {}
    for key, (name, _) in REPORTS.items():
        progress(name)
        try:
            reports[key] = fetch_report(key, today, fetch, sleep)
        except FoisError as error:
            raise FoisError(f"{name}: {error}") from error
    return reports
