# Evaluation report

- LLM: `qwen3.5:4b` · query analysis: `rules` · embeddings: `Qwen/Qwen3-Embedding-0.6B` · reranker: `cross-encoder/ms-marco-MiniLM-L12-v2`
- 18 labelled questions · context size k=6 chunks

## Retrieval quality by strategy

| Strategy | Recall@k | Hit@1 | MRR | Retrieval p50 (ms) | Rerank p50 (ms) |
|---|---|---|---|---|---|
| vector | 0.98 | 0.89 | 0.94 | 8 | 0 |
| keyword | 0.95 | 0.78 | 0.88 | 9 | 0 |
| hybrid | 1.00 | 0.89 | 0.94 | 9 | 0 |
| hybrid+rerank | 0.99 | 0.89 | 0.94 | 9 | 233 |

## Latency (ms)

| Stage | p50 | p95 |
|---|---|---|
| query_analysis | 1 | 3 |
| embed_query | 82 | 100 |
| retrieval | 9 | 10 |
| rerank | 220 | 295 |
| generation | 8681 | 13071 |
| total (end-to-end) | 9164 | 13542 |
| time_to_first_token | 5126 | 7664 |

## Per question (hybrid+rerank)

| User | Question | Recall | MRR | Retrieved emails |
|---|---|---|---|---|
| alex | What did Sarah say about the Q4 budget? | 1.00 | 1.00 | budget-1, budget-4, budget-3 |
| alex | Show me emails discussing the API integration project | 0.80 | 1.00 | api-1, api-5, api-4, api-2, budget-4 |
| alex | When did I last hear from the marketing team? | 1.00 | 0.50 | mkt-2, mkt-4 |
| alex | Summarize all conversations about the product launch | 1.00 | 1.00 | launch-1, launch-2, launch-3, budget-2, mkt-1, launch-5, budget-3, mkt-4, launch-4, mkt-3 |
| alex | How much did the Product team get approved for Q4? | 1.00 | 1.00 | budget-3, budget-2, budget-1, budget-4, mkt-1 |
| alex | Why was the Atlas 2.0 launch date moved? | 1.00 | 1.00 | launch-3, launch-1, launch-4, mkt-1, mkt-4, launch-2 |
| alex | What is the sandbox rate limit for PayFlow? | 1.00 | 1.00 | api-2, api-3, api-1, api-4, budget-5, budget-2 |
| alex | When does the PayFlow v2 sandbox get deprecated and what changes in v3? | 1.00 | 1.00 | api-3, api-4, launch-3, budget-5, api-2 |
| alex | How is webhook security handled in the payments integration? | 1.00 | 1.00 | api-4, api-5, api-1, api-2, mkt-2 |
| alex | Who owns the go/no-go meeting for the launch? | 1.00 | 1.00 | launch-5, launch-4, api-1, mkt-1, mkt-4 |
| alex | What were the results of the October webinar? | 1.00 | 1.00 | mkt-2, launch-3, api-4, misc-1, mkt-1, mkt-4 |
| alex | Are we over budget on cloud costs? | 1.00 | 0.33 | budget-1, budget-3, budget-4, budget-5, budget-2 |
| alex | What did beta customers think of the new dashboard? | 1.00 | 1.00 | launch-2, launch-1, mkt-3, budget-4, mkt-1, budget-2 |
| alex | When is the production go-live for payments? | 1.00 | 1.00 | api-5, api-4, launch-5, api-1, mkt-2, launch-4 |
| alex | When is the holiday party? | 1.00 | 1.00 | misc-2, misc-0, misc-6, fy27, launch-3, launch-5 |
| jordan | What did Sarah say about the Q4 budget? | 1.00 | 1.00 | budget-1, budget-2 |
| jordan | What price change is MediSupply proposing? | 1.00 | 1.00 | vendor-1, budget-1, budget-2, misc-3, audit-1, misc-1 |
| jordan | What do I own for the audit prep? | 1.00 | 1.00 | audit-1, budget-1, misc-3, misc-0, misc-1 |

## Generated answers

**[alex] What did Sarah say about the Q4 budget?**

Sarah Chen finalized the Q4 operating budget at $1.2M on October 2, 2026, with Product allocated $300K (reduced from $340K), Engineering $490K (with a 12% cloud spend reduction required vs Q3 and headcount frozen until January), and Marketing $410K [3][4]. She noted that any single expenditure over $10K requires her sign-off and confirmed she would conduct a mid-quarter review in November [3].

**[alex] Show me emails discussing the API integration project**

The following emails discuss the PayFlow API integration project:

*   **[1]** Dev Patel (Sep 22, 2026) outlines the kickoff scope, including OAuth 2.0 auth, payment intents, and webhooks, with a target production date of early December.
*   **[3]** Dev Patel (Nov 14, 2026) confirms the integration is complete in staging, attached to a technical spec detailing v3 endpoints and HMAC-SHA256 webhook security.
*   **[4]** Lena Okafor (Oct 9, 2026) reports that OAuth is working but notes failing webhook retries due to a missing trailing slash in the Northwind endpoint URL.
*   **[5]** Dev Patel (Nov 14, 2026) reiterates that the integration is fully migrated and passing tests, noting remaining pre-production tasks like load testing and security reviews.
*   **[6]** While primarily about budget, Sarah Chen (Nov 20, 2026) mentions AWS costs are over plan "mostly due to the staging environment for the API integration" and asks Dev to shut down the old v2 sandbox cluster.

**[alex] When did I last hear from the marketing team?**

You last heard from the marketing team on **December 4, 2026**, when they notified you and Rachel Kim that the Atlas 2.0 launch assets (landing page, blog draft, press release, and webinar deck) were ready for review with a comment deadline of December 12 [1]. This was more recent than their November 3 update regarding October's webinar results [2].

**[alex] Summarize all conversations about the product launch**

The Q4 budget for the Atlas 2.0 launch was initially requested at $340K by Alex Rivera on September 26 [1], but Sarah Chen finalized it at $300K on October 2 [2][3], cutting user research funding from $80K to $40K while approving designer contracts in full. Marketing allocated $150K for the launch campaign, with Priya Nair requesting feature lists and customer quotes by November 15 [4]. Alex Rivera proposed an initial launch date of January 13, 2027, with a December 12 feature freeze [5], but Rachel Kim moved this to January 20, 2027, shifting the feature freeze to December 19 to accommodate engineering buffers and marketing timing [7]. By November 24, Tom Becker requested dashboard screenshots by Friday for the landing page review [8], which Alex addressed in a checklist dated November 25 [9][10] listing key milestones like the Dec 5 pagination fix and Dec 9 PayFlow rollout. On December 5, Rachel Kim confirmed engineering and marketing were "green" but noted support was "yellow" due to delayed help center articles, assigning Alex to create a catch-up plan while keeping the January 15 go/no-go meeting [12].

**[alex] How much did the Product team get approved for Q4?**

The Product team was approved for **$300,000** for Q4 [1][2]. This represents a reduction from their initial request of $340,000, specifically due to cuts in the user research line item (reduced to $40,000) while designer contracts were approved in full [1][3].

**[alex] Why was the Atlas 2.0 launch date moved?**

The Atlas 2.0 launch date was moved from January 13 to January 20, 2027, by Rachel Kim on November 10, 2026 [1]. This change was made to provide engineering with a buffer and allow marketing to run the customer webinar during the same week as the launch. The delay also accommodates the migration of PayFlow v3, which requires a production rollout scheduled for December 9 [3][6].

**[alex] What is the sandbox rate limit for PayFlow?**

The sandbox rate limit for PayFlow is 100 requests per second per client [1]. This reminder was provided by Lena Okafor from PayFlow on October 9, 2026.

**[alex] When does the PayFlow v2 sandbox get deprecated and what changes in v3?**

The PayFlow v2 sandbox is deprecated on November 15, 2026 [1]. Key changes for the v3 API include a new idempotency-key header requirement and a renamed refund endpoint at `/v3/refunds` [1]. Dev Patel has already completed the migration to v3 in staging ahead of this deadline [2], with technical details confirming the use of OAuth 2.0, HMAC-SHA256 webhook security, and UUID-based idempotency keys [3].

**[alex] How is webhook security handled in the payments integration?**

Webhook security relies on HMAC-SHA256 signatures sent in the `PayFlow-Signature` header, with a 5-minute tolerance for verification [1]. This approach was confirmed during the security review prior to production deployment [3], and it aligns with the original technical scope defined at kickoff [4]. Lena Okafor from PayFlow also noted earlier that webhook retries were failing due to a missing trailing slash in the endpoint URL, which Dev Patel addressed before final sign-off [5].

**[alex] Who owns the go/no-go meeting for the launch?**

Rachel Kim assigned Alex Rivera to own the go/no-go meeting for the Atlas 2.0 launch [1]. This responsibility is also confirmed in the launch checklist, where Rachel is listed as the owner of the January 15 go/no-go meeting [2][3].

**[alex] What were the results of the October webinar?**

The October webinar had 642 registrations with 281 live attendees (44%), generating 37 sales-qualified leads. The top attendee question was about PayFlow payments integration, which Northwind Marketing plans to feature in the upcoming launch messaging [1].

**[alex] Are we over budget on cloud costs?**

Yes, Engineering is currently running **$23K over plan** on cloud costs [3]. This overspend is primarily attributed to the staging environment for an API integration [3]. Dev Patel has confirmed he will shut down the old v2 sandbox cluster this week, which is expected to save approximately $9K/month [5].

**[alex] What did beta customers think of the new dashboard?**

Beta customers loved the new dashboard, giving it an NPS score of 52 out of a sample of 18 respondents [1]. However, six users reported slow load times when managing accounts with over 10,000 records, prompting Dev Patel to implement pagination as a fix for the next sprint [1].

**[alex] When is the production go-live for payments?**

The production go-live for PayFlow payments is scheduled for **Tuesday, December 9 at 10am ET**, initially behind a feature flag for 10% of customers [1]. This date was confirmed in Dev Patel's update on December 3, 2026, following a passed load test and signed-off security review [1]. The timeline aligns with the "PayFlow production rollout" milestone listed as Dec 9 in Alex Rivera's November 25 checklist [6], which also notes that this item is owned by Dev Patel [4][6].

**[alex] When is the holiday party?**

The holiday party is scheduled for December 18 at 6pm at the Harbor Loft [1].

**[jordan] What did Sarah say about the Q4 budget?**

Sarah Lopez stated that Clinical operations' Q4 budget is $2.8 million, with the Riverside clinic expansion being the largest line item at $1.1 million [1]. She also warned Jordan Blake to keep overtime expenses under $150K for the quarter, noting they were 30% over in Q3 [1]. Later, on November 17, 2026, she informed Jordan that overtime had already reached $132K and suggested moving two night-shift nurses from agency contracts to the internal float pool to save approximately $40K [2].

**[jordan] What price change is MediSupply proposing?**

MediSupply is proposing a **4% price increase** on gloves and gowns, which they are offsetting with free next-day delivery [1]. This proposal was communicated by Erin Walsh on October 14, 2026.

**[jordan] What do I own for the audit prep?**

For the Joint Commission audit prep, you (Jordan) are responsible for **expired fire-drill records** [1][2]. Omar Haddad has taken ownership of the hand hygiene compliance logs [1], and while there is a separate task for medication storage temperature logs assigned to Pharmacy [2], your specific duty remains the fire drills.

