# Dhrona SEO: team guide

This guide is for everyone on the team who uses the SEO platform. It explains what the
platform does, what costs money, and how to report a problem. Ask the platform owner for
the address.

## Getting in

- **Sign in** with Google, or with email and password.
- **Joining an organization:** to join one, you need an invite. It arrives by email; open
  the link and sign in with the same email address.
- **Roles:** what you can do depends on your role in the organization.

  | Role | Can do |
  |---|---|
  | Owner | Everything, including the monthly budget and other owners |
  | Admin | Run every tool; add and remove projects; invite members and viewers |
  | Member | Run the tools that cost money: research, rank checks, audits |
  | Viewer | Read everything, run nothing |

## Projects

A project is one website, such as `example.com`. Admins and owners create projects. Every
tool works inside a project.

## The tools

| Tool | What it does | Cost |
|---|---|---|
| Keyword research | Ideas, search volume and difficulty for a seed keyword. You can add Google Ads volume. | About 1 cent per search; Google Ads volume adds about 9 cents. The cost is shown before you run it. The same search within 24 hours is free. |
| Domain overview | Traffic and top keywords for any domain | About 6 cents. The cost is shown first. |
| Rank tracking | Your position in Google for tracked keywords. Checked every day at 02:00 UTC, or on demand with "Check now". | Well under a cent per keyword per check; deeper checks cost more. "Check now" shows the cost. |
| Site audit | Crawls up to 500 pages of the project's site and lists problems: broken links, missing titles, slow pages, redirect chains and more. It ends with a score from 0 to 100, and you get an email when it finishes. | The crawl is free. Lighthouse page speed for up to 10 pages is optional: $0.005 a page, shown before you start. |

Results take a moment. Audits run in the background, and you can leave the page and come
back.

## Money

- **Budget:** every organization has a monthly budget for paid data.
- **Usage page:** shows what has been spent and on what.
- **Alerts:** owners get an email at 80% of the budget.
- **At 100%:** paid tools stop until the next month, or until an owner raises the budget.
- **Free:** the site audit crawl and reading results you already have.
- **Doing it again:** before you repeat a search, check whether the result from earlier
  today is still on screen.

## Good to know

- The audit crawler identifies itself as `DhronaSEOBot`. It follows `robots.txt` and the
  site's crawl-delay setting. Pages that `robots.txt` blocks are listed, not crawled.
- Audit and research results belong to your organization. Other organizations on the
  platform cannot see them.
- Some pages only show their content with JavaScript. The audit flags these as
  "JavaScript rendering suspected" instead of judging them.

## Reporting a problem

Send the platform owner:

- the page address (copy it from the browser);
- what you did;
- what you expected, and what happened instead;
- a screenshot if it helps.

Mention if it blocks your work.

**Never send passwords or API keys in a report.**
