# Last bot run: Wednesday, December 30, 2026 at 5:42 PM (Central)

### ❌ The kiosk was not updated (unexpected error)
UnicodeDecodeError: 'utf-16-le' codec can't decode byte 0x36 in position 14: truncated data
```
Traceback (most recent call last):
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/pdfplumber/page.py", line 298, in parse
    extras[k] = v.decode("utf-8")
                ^^^^^^^^^^^^^^^^^
UnicodeDecodeError: 'utf-8' codec can't decode byte 0x85 in position 11: invalid start byte

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 1352, in <module>
    main()
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 1306, in main
    pages = analyze_pdf(pdf)
            ^^^^^^^^^^^^^^^^
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 348, in analyze_pdf
    links = sorted({h["uri"].strip() for h in (p.hyperlinks or []) if h.get("uri")})
                                               ^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/pdfplumber/page.py", line 340, in hyperlinks
    return [a for a in self.annots if a["uri"] is not None]
                       ^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/pdfplumber/page.py", line 332, in annots
    parsed = list(map(parse, raw))
             ^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/pdfplumber/page.py", line 301, in parse
    extras[k] = v.decode("utf-16")
                ^^^^^^^^^^^^^^^^^^
UnicodeDecodeError: 'utf-16-le' codec can't decode byte 0x36 in position 14: truncated data

```
The kiosk keeps showing the current events, and past events still disappear on their own.
