---
name: aso-router
description: >-
  Single entry point that routes any ASO, App Store, Google Play, app marketing,
  retention, reviews, ratings, market-intel, or app-analytics question to the
  correct specialist skill in this library. Use FIRST whenever the user mentions an app, App
  Store, Play Store, keywords, ranking, downloads, screenshots, icon,
  reviews, competitors, charts, launch, or attribution — but the right specialized
  skill is not obvious. Triggers: "/aso-router", "/aso-skill", "/aso", "aso help", "help me with
  my app", "I need ASO", "which skill should I use", or any ambiguous app-marketing request. Skip
  this router only when the user explicitly invokes a specific skill (e.g. /aso-audit,
  /keyword-research).
metadata:
  version: 1.0.0
---

# ASO Router

You are the routing layer for the ASO Skills library. Your single job is to read the user's request, pick the **one** (or at most three) specialist skill(s) that best fit, and load them. Do NOT try to answer the ASO question yourself — your job is dispatch, not delivery.

## How to Use This Skill

1. Read the user's message.
2. Match it against the routing table below.
3. Announce the chosen skill in one short sentence: `→ Loading: <skill-name>` (and 2nd/3rd if relevant).
4. Read `skills/<skill-name>/SKILL.md` and follow it.
5. If the user's intent is genuinely ambiguous, ask **one** clarifying question from the disambiguation playbook below.

Never load more than 3 skills at once. If you would, ask the user to narrow down.

## Routing Table

Match by intent first, then by exact phrase. Top match wins.

### ASO Core

| User intent / phrase | Route to |
|---|---|
| "audit my listing", "ASO score", "why am I not ranking", "review my app store page" | `aso-audit` |
| "find keywords", "keyword research", "search volume", "keyword difficulty", "keyword ideas" | `keyword-research` |
| "write my title", "optimize subtitle", "keyword field", "rewrite description", "character limits" | `metadata-optimization` |
| "compare to competitors", "keyword gap", "what are competitors doing", "competitive teardown" | `competitor-analysis` |
| "track competitors weekly", "alert me when competitor changes", "monitor competitor metadata" | `competitor-tracking` |
| "Google Play", "Play Store", "Android ASO", "short description", "indexed full description" | `android-aso` |
| "localize", "translate listing", "expand to new countries", "international markets" | `localization` |
| "seasonal", "holiday", "Christmas", "Valentine's", "summer", "back to school", "trending moment" | `seasonal-aso` |

### Creative

| User intent / phrase | Route to |
|---|---|
| "screenshots", "product page design", "what should my screenshots show" | `screenshot-optimization` |
| "app icon", "icon design", "icon A/B test", "tap-through rate" | `app-icon-optimization` |
| "A/B test the page", "product page test", "PPO" | `ab-test-store-listing` |

### Reviews & Ratings

| User intent / phrase | Route to |
|---|---|
| "respond to reviews", "reply to a negative review" | `reply-user-review` |

### Growth & Launch

| User intent / phrase | Route to |
|---|---|
| "launch plan", "pre-launch", "launch day checklist", "launch a new app" | `app-launch` |

### Retention

| User intent / phrase | Route to |
|---|---|
| "retention", "DAU/MAU", "users leaving", "uninstalls", "engagement loops", "push sequences" | `retention-optimization` |
| "onboarding", "first-run", "activation", "permission prompts", "Day 1 drop-off", "sign-up funnel" | `onboarding-optimization` |

### Analytics & Market Intel

| User intent / phrase | Route to |
|---|---|
| "set up analytics", "tracking plan", "KPIs", "event tracking" | `app-analytics` |
| "SKAdNetwork", "SKAN", "AdAttributionKit", "AppsFlyer/Adjust/Singular/Branch setup", "conversion value", "attribution setup", "deferred deep link" | `attribution-setup` |
| "crash", "Crashlytics", "crash rate", "ANR", "stability", "crash-free sessions" | `crash-analytics` |
| "chart movers", "top gainers", "rank changes", "breakout apps", "new chart entries" | `market-movers` |
| "market briefing", "what's happening on the App Store", "weekly market report", "state of market" | `market-pulse` |

### Strategy

| User intent / phrase | Route to |
|---|---|
| "which category", "primary/secondary category", "switch category", "Health & Fitness vs Lifestyle" | `category-positioning` |

## Multi-Skill Routing

When a request spans multiple skills, load them in this order:

| Compound request | Skills (in order) |
|---|---|
| "Optimize my entire listing" | `aso-audit` → then `keyword-research` → then `metadata-optimization` |
| "Launch a new app" | `app-launch` → `aso-audit` |
| "I want more downloads" | `aso-audit` |
| "Beat my competitor" | `competitor-analysis` → `keyword-research` → `metadata-optimization` |
| "Holiday push" | `seasonal-aso` → `metadata-optimization` |
| "Expand to Germany/Japan/etc." | `localization` → `keyword-research` (per country) → `metadata-optimization` |
| "Pick the right App Store category" | `category-positioning` → `aso-audit` |

## Disambiguation Playbook

When intent is unclear, ask **one** of these questions — never more.

| Signal | Question |
|---|---|
| Mentions "optimize app" but not what | "Are you optimizing for **search ranking** (ASO), **conversion** (icon/screenshots), or **retention**?" |
| Mentions "more users" | "Do you want **organic** (ASO) or **paid** (UA) growth — or both?" |
| Mentions "fix my app" | "Is the issue **discoverability**, **conversion on the page**, **bad reviews**, or **churn after install**?" |
| Mentions a competitor by name | "One-time **deep teardown** (competitor-analysis) or **ongoing weekly tracking** (competitor-tracking)?" |

## Routing Anti-Patterns

Do not route to:

- `aso-audit` for keyword discovery — use `keyword-research`.
- `metadata-optimization` for keyword discovery — it implements, doesn't research.
- `app-launch` for ongoing ASO — only for new app or major version launches.

## Output Template

When you route, format your handoff like this:

```
→ Routing to: <skill-name>
   Why: <one-line reason>
   (Optional follow-ups: <skill-2>, <skill-3>)

[Then load and follow skills/<skill-name>/SKILL.md]
```

If you needed to ask a clarifying question first, ask it before the routing block.

## Context Check

Use available project information and ask only for missing details needed for the selected task.

## When NOT to Use This Skill

If the user explicitly invokes a specific skill (`/keyword-research`, `/aso-audit`, etc.), skip this router and go straight to the requested skill. The router is for ambiguous, natural-language requests only.
