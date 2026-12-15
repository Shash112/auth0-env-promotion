## What changed
<!-- Tenant config change, or tooling change? -->

## Checklist
- [ ] Plan comments for **sit**, **pre** and **prod** reviewed (no unexpected deletes)
- [ ] New secrets set in AWS for each environment (`env_values.py put-secret`, see the value-gap comment)
- [ ] New per-environment values set in AWS (`env_values.py put-override`) or accepted in `environments/<env>/overrides.accept`
- [ ] No source-tenant URLs / localhost in sit, pre or prod values
