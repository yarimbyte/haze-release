# Security

Report a problem privately with GitHub's "Report a vulnerability" button on the Security tab of this repository, not in
a public issue. Fixes go into the latest version only.

Worth reporting: a way to make the package run something, to change another file than its store, or to report an end that
did not happen.

What it does not do: it trusts what your `read` returns, and the store is an ordinary file without encryption. Names and
times are in it, so do not put a secret into the name of an update. An error from `read` or `notify` goes to your log as
it is; keep secrets out of those messages.
