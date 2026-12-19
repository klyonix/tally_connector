"""
What a GSTIN can be checked for without asking anybody.

Tally takes a party's GSTIN as it is given. A number with a wrong digit, one in
lower case, a PAN sent where a GSTIN belongs, or one whose state code disagrees
with the address it sits on all import without a word, and surface later as an
invoice the buyer cannot claim or a return that does not match. So these are
checked here, before the file is written.

Three things are checked, and none needs a network:

- **Shape.** Fifteen characters, digits and capital letters only.
- **Check digit.** The fifteenth character is computed from the first fourteen
  by the GST network's published mod-36 scheme, so a mistyped character is
  caught whatever kind of registration the number is.
- **State.** The first two digits are the state code of the registration, and
  an address in another state is either the wrong GSTIN or the wrong state.

Whether a number is registered, active or belongs to this party can only be
asked of the GST portal, and that is not done here.

Pure: no frappe.
"""

from __future__ import annotations

import re

from tally_erpnext_connector.tally.extract_rules import tally_key

LENGTH = 15
ALPHABET = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ"
SHAPE = re.compile(r"^[0-9A-Z]{15}$")

# The two-digit code that opens a GSTIN, by state or union territory, as the
# GST network numbers them.
STATE_CODES = {
	"Jammu and Kashmir": "01",
	"Himachal Pradesh": "02",
	"Punjab": "03",
	"Chandigarh": "04",
	"Uttarakhand": "05",
	"Haryana": "06",
	"Delhi": "07",
	"Rajasthan": "08",
	"Uttar Pradesh": "09",
	"Bihar": "10",
	"Sikkim": "11",
	"Arunachal Pradesh": "12",
	"Nagaland": "13",
	"Manipur": "14",
	"Mizoram": "15",
	"Tripura": "16",
	"Meghalaya": "17",
	"Assam": "18",
	"West Bengal": "19",
	"Jharkhand": "20",
	"Odisha": "21",
	"Chhattisgarh": "22",
	"Madhya Pradesh": "23",
	"Gujarat": "24",
	"Dadra and Nagar Haveli and Daman and Diu": "26",
	"Maharashtra": "27",
	"Karnataka": "29",
	"Goa": "30",
	"Lakshadweep Islands": "31",
	"Kerala": "32",
	"Tamil Nadu": "33",
	"Puducherry": "34",
	"Andaman and Nicobar Islands": "35",
	"Telangana": "36",
	"Andhra Pradesh": "37",
	"Ladakh": "38",
	"Other Territory": "97",
}

# Older or shorter spellings an address may still carry, mapped to the name above.
ALIASES = {
	"Orissa": "Odisha",
	"Pondicherry": "Puducherry",
	"Lakshadweep": "Lakshadweep Islands",
	"New Delhi": "Delhi",
	"NCT of Delhi": "Delhi",
	"Uttaranchal": "Uttarakhand",
	"Andaman and Nicobar": "Andaman and Nicobar Islands",
	"Dadra and Nagar Haveli": "Dadra and Nagar Haveli and Daman and Diu",
	"Daman and Diu": "Dadra and Nagar Haveli and Daman and Diu",
	"Jammu & Kashmir": "Jammu and Kashmir",
}

# A GSTIN issued from the centre rather than a state: non-resident online
# service providers. Its first two digits are not a state.
CENTRAL = "99"

_BY_KEY = {tally_key(name): code for name, code in STATE_CODES.items()}
_BY_KEY.update({tally_key(alias): STATE_CODES[name] for alias, name in ALIASES.items()})
_NAME_OF = {code: name for name, code in STATE_CODES.items()}


def check_digit(first_fourteen: str) -> str:
	"""The fifteenth character of a GSTIN whose first fourteen are these."""
	total = 0
	for index, char in enumerate(first_fourteen):
		product = ALPHABET.index(char) * (2 if index % 2 else 1)
		total += product // 36 + product % 36
	return ALPHABET[(36 - total % 36) % 36]


def state_code(state: str) -> str | None:
	"""The GSTIN state code for a state as an address names it, or None."""
	return _BY_KEY.get(tally_key(state or ""))


def canonical_state(state: str) -> str | None:
	"""A state as the GST network names it, from any spelling an address uses; None if it is not one.

	`Tamilnadu`, `TAMIL NADU` and `Tamil-Nadu` are one state to Tally, which
	matches names that way, and to the GST network.
	"""
	code = state_code(state)
	return _NAME_OF.get(code) if code else None


def state_of(gstin: str) -> str | None:
	"""The state a GSTIN is registered in, from its first two digits; None when they name none."""
	return _NAME_OF.get((gstin or "").strip()[:2])


def well_formed(gstin: str) -> bool:
	"""A GSTIN the GST network would accept as one, whatever state it is in."""
	return not problems(gstin)


def problems(gstin: str, state: str = "") -> list[str]:
	"""What is wrong with this GSTIN, in words, or an empty list."""
	value = (gstin or "").strip()
	if not value:
		return []
	if value != value.upper():
		return [f"{value!r} is not in capitals, which is how the GST network and Tally's returns read it"]
	if len(value) != LENGTH:
		if len(value) == 10 and re.match(r"^[A-Z]{5}[0-9]{4}[A-Z]$", value):
			return [f"{value!r} is a PAN, not a GSTIN; a GSTIN is 15 characters"]
		return [f"{value!r} is {len(value)} characters; a GSTIN is {LENGTH}"]
	if not SHAPE.match(value):
		return [f"{value!r} holds characters a GSTIN cannot: only digits and capital letters"]
	expected = check_digit(value[:14])
	if value[14] != expected:
		return [
			f"{value!r} fails its check digit: the last character should be {expected!r}, so a character is mistyped"
		]
	code = state_code(state)
	if code and value[:2] not in (code, CENTRAL):
		return [
			f"{value!r} is registered in state code {value[:2]}, and the address is in {state.strip()} ({code})"
		]
	return []
