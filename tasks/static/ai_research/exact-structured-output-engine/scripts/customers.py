"""The thirty customer schemas shipped in environment/app/customers/ (written by hand, by product)."""

from decimal import Decimal as D

S = {"type": "string"}
INT = {"type": "integer"}
N = {"type": "number"}
B = {"type": "boolean"}

CUSTOMERS = {
    "c01-flight-search": {
        "type": "object",
        "additionalProperties": False,
        "required": ["from", "to", "date"],
        "properties": {
            "from": {"type": "string", "pattern": "^[A-Z]{3}$"},
            "to": {"type": "string", "pattern": "^[A-Z]{3}$"},
            "date": {"type": "string", "format": "date"},
            "passengers": {"type": "integer", "minimum": 1, "maximum": 9},
            "cabin": {"enum": ["economy", "premium", "business", "first"]},
        },
    },
    "c02-support-ticket": {
        "type": "object",
        "required": ["subject", "priority"],
        "properties": {
            "subject": {"type": "string", "minLength": 3, "maxLength": 80},
            "priority": {"enum": ["low", "normal", "high", "urgent"]},
            "tags": {"type": "array", "items": S, "maxItems": 5},
            "customer": {
                "type": "object",
                "properties": {
                    "email": {"type": "string", "format": "email"},
                    "plan": {"enum": ["free", "pro"]},
                },
                "required": ["email"],
            },
        },
    },
    "c03-invoice-line": {
        "type": "object",
        "additionalProperties": False,
        "required": ["sku", "qty", "unit_price"],
        "properties": {
            "sku": {"type": "string", "pattern": "^[A-Z0-9]{4,12}$"},
            "qty": {"type": "integer", "exclusiveMinimum": 0},
            "unit_price": {"type": "number", "minimum": 0, "multipleOf": D("0.01")},
            "discount_pct": {"type": "number", "minimum": 0, "maximum": 100},
        },
    },
    "c04-weather-report": {
        "type": "object",
        "required": ["station", "observed_at", "temp_c"],
        "properties": {
            "station": S,
            "observed_at": {"type": "string", "format": "date-time"},
            "temp_c": {"type": "number", "minimum": -90, "maximum": 60},
            "wind": {
                "type": "object",
                "properties": {
                    "speed_kmh": {"type": "number", "minimum": 0},
                    "dir": {"type": "integer", "minimum": 0, "exclusiveMaximum": 360},
                },
            },
            "conditions": {
                "type": "array",
                "items": {"enum": ["rain", "snow", "fog", "clear", "wind"]},
                "uniqueItems": True,
                "maxItems": 3,
            },
        },
    },
    "c05-tool-call-search": {
        "type": "object",
        "additionalProperties": False,
        "required": ["tool", "arguments"],
        "properties": {
            "tool": {"const": "web_search"},
            "arguments": {
                "type": "object",
                "additionalProperties": False,
                "required": ["query"],
                "properties": {
                    "query": {"type": "string", "minLength": 1},
                    "top_k": {"type": "integer", "minimum": 1, "maximum": 20},
                    "site": {"type": ["string", "null"]},
                },
            },
        },
    },
    "c06-calculator-call": {
        "type": "object",
        "required": ["op", "args"],
        "properties": {
            "op": {"enum": ["add", "sub", "mul", "div"]},
            "args": {
                "type": "array",
                "prefixItems": [N, N],
                "items": False,
                "minItems": 2,
            },
        },
    },
    "c07-shipment-event": {
        "type": "object",
        "required": ["tracking", "status"],
        "properties": {
            "tracking": {"type": "string", "pattern": "^1Z[0-9A-Z]{16}$"},
            "status": {
                "enum": [
                    "label",
                    "in_transit",
                    "out_for_delivery",
                    "delivered",
                    "exception",
                ]
            },
            "location": {
                "type": "object",
                "properties": {
                    "city": S,
                    "country": {"type": "string", "minLength": 2, "maxLength": 2},
                },
            },
        },
        "if": {"properties": {"status": {"const": "exception"}}},
        "then": {
            "required": ["reason"],
            "properties": {"reason": {"type": "string", "maxLength": 120}},
        },
    },
    "c08-bank-transfer": {
        "type": "object",
        "additionalProperties": False,
        "required": ["amount", "currency", "beneficiary"],
        "properties": {
            "amount": {
                "type": "number",
                "exclusiveMinimum": 0,
                "multipleOf": D("0.01"),
                "maximum": 1000000,
            },
            "currency": {"enum": ["EUR", "USD", "GBP", "INR"]},
            "beneficiary": {
                "type": "object",
                "required": ["name"],
                "properties": {
                    "name": {"type": "string", "minLength": 1},
                    "iban": {"type": "string", "pattern": "^[A-Z]{2}[0-9]{2}"},
                },
            },
            "reference": {"type": "string", "maxLength": 35},
        },
    },
    "c09-calendar-event": {
        "type": "object",
        "required": ["title", "start"],
        "properties": {
            "title": S,
            "start": {"type": "string", "format": "date-time"},
            "end": {"type": "string", "format": "date-time"},
            "attendees": {
                "type": "array",
                "items": {"type": "string", "format": "email"},
            },
            "all_day": B,
        },
        "dependentRequired": {"end": ["start"]},
    },
    "c10-product-review": {
        "type": "object",
        "required": ["rating", "text"],
        "properties": {
            "rating": {"type": "integer", "minimum": 1, "maximum": 5},
            "text": {"type": "string", "minLength": 10, "maxLength": 500},
            "pros": {"type": "array", "items": S},
            "cons": {"type": "array", "items": S},
            "lang": {"enum": ["en", "fr", "de", "ja", "hi"]},
        },
    },
    "c11-signup-form": {
        "type": "object",
        "additionalProperties": False,
        "required": ["username", "email", "accept_terms"],
        "properties": {
            "username": {"type": "string", "pattern": "^[a-z][a-z0-9_]{2,15}$"},
            "email": {"type": "string", "format": "email"},
            "accept_terms": {"const": True},
            "referrer": {"type": "string", "format": "uuid"},
        },
    },
    "c12-sensor-batch": {
        "type": "object",
        "required": ["device", "readings"],
        "properties": {
            "device": {"type": "string", "format": "uuid"},
            "readings": {
                "type": "array",
                "minItems": 1,
                "maxItems": 4,
                "items": {
                    "type": "object",
                    "required": ["t", "v"],
                    "properties": {
                        "t": {"type": "integer", "minimum": 0},
                        "v": {"type": "number"},
                    },
                },
            },
        },
    },
    "c13-recipe": {
        "type": "object",
        "required": ["name", "servings", "ingredients"],
        "properties": {
            "name": S,
            "servings": {"type": "integer", "minimum": 1},
            "ingredients": {
                "type": "array",
                "minItems": 1,
                "items": {
                    "type": "object",
                    "required": ["item"],
                    "properties": {
                        "item": S,
                        "grams": {"type": "number", "exclusiveMinimum": 0},
                    },
                },
            },
            "vegetarian": B,
        },
    },
    "c14-job-posting": {
        "type": "object",
        "required": ["title", "location", "remote"],
        "properties": {
            "title": S,
            "location": S,
            "remote": B,
            "salary": {
                "type": "object",
                "properties": {
                    "min": INT,
                    "max": INT,
                    "currency": {"enum": ["EUR", "USD"]},
                },
                "required": ["min", "max"],
            },
            "level": {"enum": ["junior", "mid", "senior", "staff"]},
        },
    },
    "c15-insurance-claim": {
        "type": "object",
        "required": ["policy", "kind"],
        "properties": {
            "policy": {"type": "string", "pattern": "^P-[0-9]{6}$"},
            "kind": {"enum": ["auto", "home", "travel"]},
            "amount": {"type": "number", "minimum": 0},
        },
        "oneOf": [
            {"properties": {"kind": {"const": "auto"}}, "required": ["plate"]},
            {"properties": {"kind": {"enum": ["home", "travel"]}}},
        ],
    },
    "c16-library-loan": {
        "type": "object",
        "additionalProperties": False,
        "required": ["isbn", "member", "due"],
        "properties": {
            "isbn": {"type": "string", "pattern": "^97[89][0-9]{10}$"},
            "member": {"type": "integer", "minimum": 1},
            "due": {"type": "string", "format": "date"},
        },
    },
    "c17-car-rental": {
        "type": "object",
        "required": ["pickup", "dropoff", "class"],
        "properties": {
            "pickup": {"type": "string", "format": "date-time"},
            "dropoff": {"type": "string", "format": "date-time"},
            "class": {"enum": ["mini", "compact", "suv", "van"]},
            "extras": {
                "type": "array",
                "items": {"enum": ["gps", "child_seat", "snow_chains"]},
                "uniqueItems": True,
                "maxItems": 3,
            },
        },
    },
    "c18-chess-move": {
        "type": "object",
        "required": ["from", "to"],
        "additionalProperties": False,
        "properties": {
            "from": {"type": "string", "pattern": "^[a-h][1-8]$"},
            "to": {"type": "string", "pattern": "^[a-h][1-8]$"},
            "promotion": {"enum": ["q", "r", "b", "n"]},
        },
    },
    "c19-translation-job": {
        "type": "object",
        "required": ["source", "target", "text"],
        "properties": {
            "source": {"type": "string", "minLength": 2, "maxLength": 5},
            "target": {"type": "string", "minLength": 2, "maxLength": 5},
            "text": {"type": "string", "maxLength": 200},
        },
        "not": {
            "properties": {"source": {"const": "en"}, "target": {"const": "en"}},
            "required": ["source", "target"],
        },
    },
    "c20-sentiment-label": {
        "type": "object",
        "additionalProperties": False,
        "required": ["label", "confidence"],
        "properties": {
            "label": {"enum": ["negative", "neutral", "positive"]},
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        },
    },
    "c21-geocode-result": {
        "type": "object",
        "required": ["lat", "lon"],
        "properties": {
            "lat": {"type": "number", "minimum": -90, "maximum": 90},
            "lon": {"type": "number", "minimum": -180, "maximum": 180},
            "address": S,
            "precision": {"enum": ["rooftop", "street", "city"]},
        },
    },
    "c22-survey-answer": {
        "type": "object",
        "propertyNames": {"pattern": "^q[0-9]{1,2}$"},
        "minProperties": 1,
        "additionalProperties": {
            "type": ["integer", "string"],
            "maxLength": 140,
            "minimum": 1,
            "maximum": 10,
        },
    },
    "c23-payroll-entry": {
        "type": "object",
        "required": ["employee", "period", "gross"],
        "properties": {
            "employee": {"type": "string", "pattern": "^E[0-9]{5}$"},
            "period": {"type": "string", "pattern": "^[0-9]{4}-(0[1-9]|1[0-2])$"},
            "gross": {"type": "number", "minimum": 0, "multipleOf": D("0.01")},
            "bonus": {"type": "number", "minimum": 0},
        },
        "dependentSchemas": {
            "bonus": {
                "required": ["approved_by"],
                "properties": {
                    "approved_by": {"type": "string", "pattern": "^E[0-9]{5}$"}
                },
            }
        },
    },
    "c24-pick-list": {
        "type": "array",
        "minItems": 1,
        "maxItems": 5,
        "items": {
            "type": "object",
            "required": ["bin", "sku", "qty"],
            "properties": {
                "bin": {"type": "string", "pattern": "^[A-Z]-[0-9]{2}-[0-9]{2}$"},
                "sku": S,
                "qty": {"type": "integer", "minimum": 1},
            },
        },
    },
    "c25-ab-test-config": {
        "type": "object",
        "required": ["name", "variants"],
        "properties": {
            "name": S,
            "variants": {
                "type": "array",
                "minItems": 2,
                "maxItems": 4,
                "items": {
                    "type": "object",
                    "required": ["id", "weight"],
                    "properties": {
                        "id": S,
                        "weight": {
                            "type": "number",
                            "exclusiveMinimum": 0,
                            "maximum": 1,
                        },
                    },
                },
            },
            "start": {"type": "string", "format": "date"},
        },
        "$defs": {"unused": {"type": "string"}},
    },
    "c26-dns-record": {
        "type": "object",
        "required": ["type", "name", "value"],
        "properties": {
            "type": {"enum": ["A", "AAAA", "CNAME"]},
            "name": S,
            "ttl": {"type": "integer", "minimum": 60},
        },
        "if": {"properties": {"type": {"const": "A"}}},
        "then": {"properties": {"value": {"type": "string", "format": "ipv4"}}},
        "else": {
            "if": {"properties": {"type": {"const": "AAAA"}}},
            "then": {"properties": {"value": {"type": "string", "format": "ipv6"}}},
            "else": {"properties": {"value": {"type": "string", "pattern": "\\.$"}}},
        },
    },
    "c27-org-chart": {
        "$defs": {
            "person": {
                "type": "object",
                "required": ["name"],
                "additionalProperties": False,
                "properties": {
                    "name": S,
                    "reports": {
                        "type": "array",
                        "items": {"$ref": "#/$defs/person"},
                        "maxItems": 3,
                    },
                },
            }
        },
        "$ref": "#/$defs/person",
    },
    "c28-api-error": {
        "$id": "https://schemas.local/errors/v2/error.json",
        "$defs": {
            "code": {
                "$id": "codes.json",
                "enum": ["E_AUTH", "E_LIMIT", "E_INPUT", "E_INTERNAL"],
            }
        },
        "type": "object",
        "required": ["code", "message"],
        "properties": {
            "code": {"$ref": "codes.json"},
            "message": {"type": "string", "maxLength": 200},
            "retry_after": {"type": "integer", "minimum": 0},
        },
    },
    "c29-legacy-filter": {
        "type": "object",
        "properties": {"field": S, "value": S},
        "unevaluatedProperties": False,
    },
    "c30-coupon": {
        "type": "object",
        "required": ["code", "percent_off", "max_uses"],
        "properties": {
            "code": {"type": "string", "pattern": "^[A-Z]{4}$", "minLength": 5},
            "percent_off": {"type": "integer", "minimum": 1, "maximum": 90},
            "max_uses": {"type": "integer", "minimum": 1},
        },
    },
}
