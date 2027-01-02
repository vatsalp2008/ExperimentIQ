# ADR-017: Targeting rules decide who takes part, before anybody gets a group

**Status:** Accepted

## Context
Every user could take part in every experiment. Many changes are only for some of them:
a welcome page for people who have just signed up, a button that only exists on phones, a
price in one country. Counting everybody else as well hides the effect, because most of
them never saw the change.

The spec asks for rules such as "new users only" and "these countries", and for the
reason why a user was eligible to be kept in the log.

## Decision
- **An experiment can be limited** to countries, devices and the age of an account. An
  age of 0 days means new users only. The rules are part of the definition, so every
  version in the registry has them ([ADR-012](ADR-012-experiment-registry.md)).
- **The rules come first, then the hash.** Somebody outside the rules gets no group, the
  answer says `"eligible": false`, and nothing is written down.
- **A missing attribute is an error that names it.** It is not "not eligible".
- **Whoever has a group keeps it,** also when their country, their account's age or the
  rules have changed since.
- **The reason is stored with the assignment:** the attributes that were checked. It is
  copied to the warehouse along with the group.

## Rationale
- **Deciding before logging prevents a sample ratio mismatch.** If everybody got a group
  first and some were removed later, anything that removes more of one group would bias
  the comparison ([ADR-007](ADR-007-srm-hard-block.md)). The rules never look at the
  group, and the hash never looks at the attributes.
- **An error is loud, "not eligible" is silent.** An app that forgets to send the country
  would otherwise get a normal answer for every user, and after two weeks the experiment
  would be empty. One broken rule is enough to say no, though, even if other attributes
  are missing.
- **Keeping the group protects the comparison.** In an experiment for new users, everybody
  is too old the next day. Dropping them then would leave only their first visit.
- **Rules that make no sense are refused.** Ignoring a misspelled one would let everybody
  in, and an empty list of countries would let in nobody.

## Consequences
- **The result is about these users.** What helps new users may not help the others.
- **The first request decides.** In an experiment for phones, somebody who first comes
  with a laptop is not in. They are once they use their phone, and from then on all their
  visits count, whatever the device.
- **Changed rules count for new users only.** Both groups change in the same way, so the
  comparison stays fair, but the result then mixes two kinds of users. A new experiment is
  the cleaner way.
- **New users have no past, so CUPED can't help.** In a simulated experiment about revenue,
  the same change then took a quarter more users to find (43,000 instead of 34,500).
- **The service believes what the app sends.** It has no user profiles to compare it with.
- **The lookup in the dashboard may not know.** It can only check what the warehouse knows
  about a user. For somebody unknown it says which attributes it would depend on.
