# Rake position on the Pending Indents page

**Why:** see the workbook's Rake_Position report (`D:\Fois_ODR_Fetch\1INDENT_STATUS_MAIN.xlsm`) on `/indents`, with
fresh FOIS data at the click of a button, without running Excel.

**What it does**
- A card at the top of `/indents`: indents and pending allotments by loading station and destination, the SAIL / Others
  summary, the wagon legend and the note. Excel and PDF downloads.
- **Refresh from FOIS** downloads the ODR (SE zone), GPWIS demand and rake allotment (CKP division) reports in the
  background and shows which one it is on. If any report fails, the last complete set stays and the page says why.
- The counting rules are those of the workbook's macro (`vba/Module1.bas`).
- Stations, destinations and wagon types are in `rake_position_lists.json`.

**Not included:** history of past refreshes (only the latest set is kept), automatic refreshes, and changes to the
page's existing tables. Those keep using the list sent by the extension, which covers more zones than this ODR download.

**Approaches for the ODR CAPTCHA**
- Send the fixed value `ODR_Fetch.py` sends. One click, but FOIS can start rejecting it. **Chosen by the user.**
- Show the CAPTCHA for the user to type. Safer against changes, one more step.
- Take ODR from the Chrome extension. No CAPTCHA value needed, but two steps.

**Supplied rakes:** an indent is left out once a rake is supplied that leaves 25 or fewer wagons to come, though FOIS
may still show all its units outstanding. The same rule is in the macro (`KeepMainLines`).

**Known differences from the workbook**
- The workbook's allotment lookup stops after 151 rows; this one has no limit.
- HSPG is an RSP station, so it counts under SAIL, next to NHSB. The workbook counts it under Others.
