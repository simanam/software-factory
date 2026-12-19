# Merge policy: what a human decides

The approver ESCALATES instead of approving when the diff touches any of these.
Run `/factory setup` to make this specific to the project.

- Database schema or migrations.
- Authentication, authorization, sessions, permissions.
- Money: prices, billing, metering, payments.
- Deleting or rewriting stored data.
- Sending anything to a person outside the team (email, SMS, notifications).
- Public claims in product copy, privacy or terms pages.
- Deploy, CI, infrastructure or environment configuration.
- A new runtime dependency.
- More than 400 changed lines, excluding lockfiles and generated files.
