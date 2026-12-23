# Common passwords

`common-passwords.txt` is the list a new password is checked against, offline (spec #69 sections 4.1 and 8). Nothing derived from a password leaves the machine.

- **Source:** the Pwdb top 1,000,000 list from [SecLists](https://github.com/danielmiessler/SecLists), `Passwords/Common-Credentials/Pwdb_top-1000000.txt`, at commit `0aa4d39c6516e68840ed1c0a10a763d2710a7c1d` (2026-12-22).
- **Licence:** MIT, Daniel Miessler and Jason Haddix. The licence text is in `LICENSE-SecLists`, beside the list.
- **What was kept:** the lines of 12 or more bytes (UTF-8), in the source's order, 31,144 of 1,000,000, which is the number the household decided on. By characters instead of bytes it would be 31,116; the 28 entries the byte count adds are shorter than 12 characters and can never match, because a password under 12 characters is refused first.
- **How it is read:** once, into a set, when the first password is checked. A password matches in any letter case.
- **To refresh it:** download the same file at a newer commit and keep lines of 12 or more bytes, `awk 'length >= 12'` in the C locale; change the commit above and the count in `tests/test_passwords.py`.
