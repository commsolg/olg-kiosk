# Last bot run: Wednesday, December 23, 2026 at 9:56 AM (Central)

### ❌ The kiosk was not updated (unexpected error)
ConnectTimeout: HTTPSConnectionPool(host='discovermass.com', port=443): Max retries exceeded with url: /church/our-lady-of-guadalupe-helotes-tx/ (Caused by ConnectTimeoutError(<HTTPSConnection(host='discovermass.com', port=443) at 0x7fddf86ad6a0>, 'Connection to discovermass.com timed out. (connect timeout=60)'))
```
e following exception:

Traceback (most recent call last):
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/adapters.py", line 696, in send
    resp = conn.urlopen(
           ^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/urllib3/connectionpool.py", line 837, in urlopen
    retries = retries.increment(
              ^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/urllib3/util/retry.py", line 564, in increment
    raise MaxRetryError(_pool, url, reason) from reason  # type: ignore[arg-type]
    ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
urllib3.exceptions.MaxRetryError: HTTPSConnectionPool(host='discovermass.com', port=443): Max retries exceeded with url: /church/our-lady-of-guadalupe-helotes-tx/ (Caused by ConnectTimeoutError(<HTTPSConnection(host='discovermass.com', port=443) at 0x7fddf86ad6a0>, 'Connection to discovermass.com timed out. (connect timeout=60)'))

During handling of the above exception, another exception occurred:

Traceback (most recent call last):
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 1331, in <module>
    main()
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 1277, in main
    url, bdate = find_bulletin(now.date())
                 ^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/home/runner/work/olg-kiosk/olg-kiosk/automation/update_events.py", line 270, in find_bulletin
    r = requests.get(PARISH_PAGE, headers=HEADERS, timeout=60)
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/api.py", line 87, in get
    return request("get", url, params=params, **kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/api.py", line 71, in request
    return session.request(method=method, url=url, **kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/sessions.py", line 651, in request
    resp = self.send(prep, **send_kwargs)
           ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/sessions.py", line 784, in send
    r = adapter.send(request, **kwargs)
        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
  File "/opt/hostedtoolcache/Python/3.12.16/x64/lib/python3.12/site-packages/requests/adapters.py", line 717, in send
    raise ConnectTimeout(e, request=request)
requests.exceptions.ConnectTimeout: HTTPSConnectionPool(host='discovermass.com', port=443): Max retries exceeded with url: /church/our-lady-of-guadalupe-helotes-tx/ (Caused by ConnectTimeoutError(<HTTPSConnection(host='discovermass.com', port=443) at 0x7fddf86ad6a0>, 'Connection to discovermass.com timed out. (connect timeout=60)'))

```
The kiosk keeps showing the current events, and past events still disappear on their own.
