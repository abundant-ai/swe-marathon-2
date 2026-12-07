# The target domains

## Decision function and question types

A Kev model implements a fixed-option decision function over an input `state` and one or more questions:

```text
f(state, questions) -> answers
  state:     str | dict | list        # short text (one sentence to a few hundred words) or structured JSON record
  questions: dict[str, Question]      # 1 or more questions answered independently against state
  answers:   dict[str, Distribution]  # calibrated probability distribution over each question's fixed options
```

The model never generates free text. Each question in `questions` is evaluated independently against `state` and has one of three `type` values (`Question = Choice | Noul | Score`):

| Question type | `criteria` schema | Model output & training `label` |
| --- | --- | --- |
| `choice` | `dict[str, str \| dict \| null]` with `1..255` named options (value is an optional description or `null`) | Probability distribution over the option keys; `label` is the winning option key (`str`). |
| `noul` | Optional `{"true": str, "false": str}` (may be omitted) | Binary yes/no probability `p(true)` in `[0, 1]`; `label` is a boolean (`true` or `false`). |
| `score` | `list[str]` of `1..255` ordered level descriptions, from lowest (`0`) to highest (`L - 1`) | Probability distribution over indices `0..L-1` (plus expected score); `label` is the integer level index (`0..L-1`). |

`instructions` on a question is usually a string, occasionally a structured object (such as `{"question": ..., "focus": ...}`). `state` may be a plain string, a structured object (`{"document": ...}`, `{"ticket": {"channel": ..., "body": ...}}`, `{"policy": ..., "case": ...}`, `{"subject": ..., "question": ...}`, `{"passage": ..., "question": ...}`), or a single-turn message list (`[{"role": "customer", "content": ...}]`).

## Use cases

Question types (`choice`, `noul`, `score`) define the answer schema: how a question's options and output probabilities are structured. The use cases below describe the kinds of real-world decisions the model is asked to make. The two are independent: one use case can use multiple question types (for example, classifying short texts uses `choice`, `score`, and `noul`), and one question type appears across multiple use cases.

The `json` blocks below contain 20 labelled examples across these use cases in Kev's request format.

### 1. Classifying short texts

Assign a topic, entity category, customer intent, question answer type, sentiment or star rating, emotion, or offensiveness judgment to a short text (a news blurb, encyclopedia entry, customer message, question, review, sentence, or social-media post).

- **Question types:** `choice` (from small topic, emotion, or answer-type sets up to fine-grained multi-dozen customer intent taxonomies), `score` (5-level star ratings or sentiment scales), and `noul` (yes/no checks such as whether an article matches a topic, whether a review is positive or recommends a business, or whether a post is offensive).
- **Shapes:** `state` appears as a plain string, `{"document": ...}`, `{"ticket": {"channel": ..., "body": ...}}`, or `[{"role": "customer", "content": ...}]`. A single request may ask more than one question about the same `state` (for example, topic + binary topic checks, or star rating + recommendation).

Examples:

```json
{
  "state": "The blender leaks around the base seal after two uses and the lid does not lock flush.",
  "questions": {
    "stars": {
      "type": "score",
      "instructions": "How many stars did this product reviewer give?",
      "criteria": [
        "1 star: very negative",
        "2 stars: negative",
        "3 stars: mixed",
        "4 stars: positive",
        "5 stars: very positive"
      ],
      "label": 1
    }
  }
}
```

```json
{
  "state": "Central bank governors voted to hold benchmark lending rates steady after quarterly inflation cooled to a three-year low.",
  "questions": {
    "topic": {
      "type": "choice",
      "instructions": "What is the topic of this article?",
      "criteria": {
        "world": "International affairs, diplomacy, and foreign politics",
        "sports": "Athletic competitions, teams, and results",
        "business": null,
        "scitech": {
          "what": "Science, engineering, software, and research"
        }
      },
      "label": "business"
    },
    "is_sports": {
      "type": "noul",
      "instructions": "Is this article about sports?",
      "label": false
    },
    "is_business": {
      "type": "noul",
      "instructions": "Is this article about business?",
      "label": true
    }
  }
}
```

```json
{
  "state": "The lead performance carries an otherwise uneven script with quiet warmth and crisp comic timing.",
  "questions": {
    "sentiment": {
      "type": "score",
      "instructions": "What is the sentiment of this review sentence?",
      "criteria": [
        "very negative",
        "negative",
        "neutral",
        "positive",
        "very positive"
      ],
      "label": 3
    }
  }
}
```

```json
{
  "state": [
    {
      "role": "customer",
      "content": "The cash machine outside the train station kept my debit card after I typed my PIN."
    }
  ],
  "questions": {
    "intent": {
      "type": "choice",
      "instructions": {
        "question": "Which banking intent best describes this customer message?",
        "focus": "Use only the information given."
      },
      "criteria": {
        "activate_card": "activate a newly delivered card",
        "atm_retained_card": "card kept by a cash machine",
        "card_fee_inquiry": null,
        "change_pin": "reset or change card PIN",
        "declined_payment": "card payment did not go through",
        "dispute_charge": "unrecognised or duplicate card charge",
        "exchange_rate_question": null,
        "international_transfer_delay": "cross-border transfer has not arrived",
        "lost_card_replacement": "replace a lost or stolen card",
        "mobile_wallet_setup": "add card to phone wallet",
        "update_address": null,
        "verify_identity": "identity check or document upload"
      },
      "label": "atm_retained_card"
    }
  }
}
```

```json
{
  "state": "MV Northwind is a diesel-electric coastal ferry built in Bergen in 1978 for passenger and vehicle crossings across western fjords. Refitted in 1999 with dual azimuth thrusters, the vessel operates daily routes between coastal island terminals.",
  "questions": {
    "category": {
      "type": "choice",
      "instructions": "Which category does the subject of this encyclopedia text belong to?",
      "criteria": {
        "company": null,
        "school": null,
        "artist": null,
        "athlete": null,
        "public_official": null,
        "vehicle": null,
        "building": null,
        "natural_place": null,
        "settlement": null,
        "animal": null,
        "plant": null,
        "book_or_work": null
      },
      "label": "vehicle"
    }
  }
}
```

```json
{
  "state": {
    "document": "Stopped by on a rainy Sunday morning and had a genuinely great meal. The sourdough toast was crisp, the poached eggs came out hot, and the staff kept coffee refills coming without hovering.\n\nParking on the side street took a few extra minutes, and the dining room gets loud once the brunch rush hits, so it is better for a lively catch-up than a quiet work call.\n\nWe will definitely come back next time we are in the neighborhood."
  },
  "questions": {
    "rating": {
      "type": "score",
      "instructions": "How many stars did this reviewer give?",
      "criteria": [
        "1 star: terrible experience",
        "2 stars: poor",
        "3 stars: average",
        "4 stars: good",
        "5 stars: excellent"
      ],
      "label": 3
    },
    "recommend": {
      "type": "noul",
      "instructions": "Would this reviewer recommend the business?",
      "criteria": {
        "true": "Clearly positive overall",
        "false": "Negative or mixed"
      },
      "label": true
    }
  }
}
```

```json
{
  "state": "The opening twenty minutes drag with clumsy exposition, and I nearly gave up on the film before the first act ended. Once the investigation moves to the shipyard, though, the pacing tightens dramatically. The two detectives bounce off each other naturally, the cinematography makes the rain-soaked docks feel lived-in, and the final courtroom scene lands every emotional beat it sets up. Imperfect at the start, yet easily one of the most gripping thrillers I have watched all year.",
  "questions": {
    "positive": {
      "type": "noul",
      "instructions": "Is this movie review positive?",
      "criteria": {
        "true": "The reviewer liked the film overall",
        "false": "The reviewer disliked the film overall"
      },
      "label": true
    }
  }
}
```

```json
{
  "state": "I cannot stop smiling after seeing my sister finally walk across the graduation stage today.",
  "questions": {
    "emotion": {
      "type": "choice",
      "instructions": "Which emotion does the writer express?",
      "criteria": {
        "sadness": null,
        "joy": null,
        "love": null,
        "anger": null,
        "fear": null,
        "surprise": null
      },
      "label": "joy"
    }
  }
}
```

```json
{
  "state": "Trying to summarize an entire season of tactical adjustments in a single chart never tells the whole story.",
  "questions": {
    "offensive": {
      "type": "noul",
      "instructions": "Is this post offensive?",
      "criteria": {
        "true": "Contains insults, threats, profanity directed at someone, or hateful content",
        "false": "Not offensive"
      },
      "label": false
    }
  }
}
```

```json
{
  "state": "How many hours does it take for light from the Sun to reach Neptune?",
  "questions": {
    "answer_type": {
      "type": "choice",
      "instructions": "What kind of answer does this question ask for?",
      "criteria": {
        "abbreviation": "Asks what an abbreviation stands for",
        "entity": "Asks about a thing, object, animal, product, or creative work",
        "description": "Asks for a definition, description, reason, or manner",
        "person": "Asks about a person, group, or organisation",
        "location": "Asks about a place",
        "number": "Asks for a number, date, count, or other numeric value"
      },
      "label": "number"
    }
  }
}
```

### 2. Reading and comparing sentences

Judge how a sentence or short passage relates to another sentence or question: whether a passage supports a yes/no question, whether a premise entails or contradicts a hypothesis, whether a sentence contains the answer to a question, or whether two high-word-overlap sentences mean the same thing.

- **Question types:** `noul` (yes/no passage QA, sentence-contains-answer checks, and paraphrase detection where swapped roles, dates, or places flip meaning despite shared words) and 3-way `choice` (`entailment`, `neutral`, `contradiction`).
- **Shapes:** `state` is a plain string or wrapped in `{"document": ...}`, `{"ticket": {"channel": ..., "body": ...}}`, or a message list.

Examples:

```json
{
  "state": {
    "ticket": {
      "channel": "email",
      "body": "Through the municipal grant portal, 1,420 neighborhood volunteers logged nearly 18,000 hours of trail restoration in 2024."
    }
  },
  "questions": {
    "relation": {
      "type": "choice",
      "instructions": "Hypothesis: \"More than 40,000 neighborhood volunteers logged restoration hours through the portal in 2024.\" How does it relate to the premise?",
      "criteria": {
        "entailment": "The hypothesis follows from the premise",
        "neutral": null,
        "contradiction": "The hypothesis contradicts the premise"
      },
      "label": "contradiction"
    }
  }
}
```

```json
{
  "state": "Admission to the botanical conservatory is free on Wednesday evenings, although timed reservations are required for groups larger than eight.",
  "questions": {
    "answers": {
      "type": "noul",
      "instructions": "Does the sentence contain the answer to this question: \"How much does it cost to visit the botanical conservatory on Wednesday evenings?\"",
      "label": true
    }
  }
}
```

```json
{
  "state": "Copper has higher electrical conductivity than aluminum at room temperature, meaning a copper wire of the same cross-section carries current with less resistive loss. Aluminum, however, has roughly one-third the density of copper and costs less per kilogram, so utilities commonly use stranded aluminum conductors around a steel core for long-distance overhead transmission lines.",
  "questions": {
    "answer": {
      "type": "noul",
      "instructions": "Does copper conduct electricity better than aluminum at room temperature?",
      "criteria": {
        "true": "The passage supports a yes answer",
        "false": "The passage supports a no answer or does not say"
      },
      "label": true
    }
  }
}
```

```json
{
  "state": {
    "ticket": {
      "channel": "email",
      "body": "Nadia transferred the archival ledger from the Oslo branch to the Bern archive in May."
    }
  },
  "questions": {
    "paraphrase": {
      "type": "noul",
      "instructions": "Does this sentence mean the same thing: \"Nadia transferred the archival ledger from the Bern archive to the Oslo branch in May.\"",
      "criteria": {
        "true": "Same meaning, possibly reworded",
        "false": "Different meaning, even if most words match"
      },
      "label": false
    }
  }
}
```

### 3. Knowledge

Answer multiple-choice questions in academic, professional, and science subjects, sometimes paired with a short supporting passage.

- **Question types:** 4-way `choice` (`a`, `b`, `c`, `d`).
- **Shapes:** `state` is `{"subject": ..., "question": ...}` for subject-tagged questions, or `{"question": ...}` / `{"passage": ..., "question": ...}` for science questions.

Examples:

```json
{
  "state": {
    "subject": "macroeconomics",
    "question": "Which central bank action directly increases the monetary base?"
  },
  "questions": {
    "answer": {
      "type": "choice",
      "instructions": "Which option correctly answers the question?",
      "criteria": {
        "a": "Raising corporate income tax rates",
        "b": "Purchasing government bonds in open-market operations",
        "c": "Increasing commercial bank reserve requirements",
        "d": "Introducing a tariff on imported consumer goods"
      },
      "label": "b"
    }
  }
}
```

```json
{
  "state": {
    "passage": "During eukaryotic cell division, sister chromatids align along the metaphase plate before spindle fibers pull them apart toward opposite poles of the cell in anaphase.",
    "question": "During which stage of mitosis do sister chromatids move toward opposite poles of the cell?"
  },
  "questions": {
    "answer": {
      "type": "choice",
      "instructions": "Which option answers the science question?",
      "criteria": {
        "a": "prophase",
        "b": "metaphase",
        "c": "anaphase",
        "d": "telophase"
      },
      "label": "c"
    }
  }
}
```

### 4. Applying written rules

Evaluate a specific case against a written policy (`state = {"policy": ..., "case": ...}`). Cases often include irrelevant distractor details and dates that require counting days.

- **Business policies:** Single-rule decisions over return windows (`noul`), age eligibility (`noul`), refund authorization by named signers (`noul`), spending thresholds (3-way `choice`), order quantity limits (3-way `choice`), and filing deadlines with a grace period (3-level `score`).
- **Compositional rules:** Nested approve-or-deny rules (`choice`: `accept` / `reject`) built from named conditions joined with `and`, `or`, `not`, `if-then-else`, and `unless`. Leaf conditions compare numbers or ranges, match names, check yes/no flags, or count elapsed days between two dates.

Examples:

```json
{
  "state": {
    "policy": "Filings received on or before the deadline are on time. Filings received within 10 days after the deadline are late but accepted. Later filings are refused.",
    "case": "The filing deadline for Marta's quarterly return was April 10, 2026. The return was received on April 18, 2026. It arrived via registered mail."
  },
  "questions": {
    "decision": {
      "type": "score",
      "instructions": "How late is this filing?",
      "criteria": [
        "On time",
        "Late but accepted",
        "Refused"
      ],
      "label": 1
    }
  }
}
```

```json
{
  "state": {
    "policy": "A refund is authorized only when the approval was signed by someone permitted to approve refunds for that account.",
    "case": "The refund approval for account 418 was signed by Elena. Only Devon may approve refunds for account 418. The refund amount is $75."
  },
  "questions": {
    "decision": {
      "type": "noul",
      "instructions": "Is the refund authorized?",
      "label": false
    }
  }
}
```

```json
{
  "state": {
    "policy": "Expense claims up to $500 are auto-approved. Claims over $500 and up to $2,500 require director sign-off. Claims over $2,500 are rejected.",
    "case": "The expense claim total is $1,250. Receipts were attached on Tuesday by the regional office."
  },
  "questions": {
    "decision": {
      "type": "choice",
      "instructions": "How is this claim handled under the policy?",
      "criteria": {
        "auto_approved": "Approved without further review",
        "director_signoff": "Requires director sign-off",
        "rejected": "Rejected outright"
      },
      "label": "director_signoff"
    }
  }
}
```

```json
{
  "state": {
    "policy": "Approve exactly when if (account value is greater than 45), use (it is not the case that (package weight is between 50 and 60, including both endpoints)); otherwise use (the elapsed days from start date to end date are at most 20). Otherwise deny. The batch reference does not affect eligibility.",
    "case": "The account value is 48. The start date is 2026-05-01. The end date is 2026-05-12. The package weight is 54. The batch reference is 904."
  },
  "questions": {
    "decision": {
      "type": "choice",
      "instructions": "Apply the policy to this case.",
      "criteria": {
        "reject": "The policy does not permit this case",
        "accept": "The policy permits this case"
      },
      "label": "reject"
    }
  }
}
```
