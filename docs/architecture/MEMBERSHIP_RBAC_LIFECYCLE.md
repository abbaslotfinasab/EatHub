# Accounts Membership & RBAC Lifecycle

Status: implementation design based on current Accounts source on repository default branch.
Scope: business-scoped employee membership, invitations, roles, permissions and revocation. Separate from platform staff administration and OAuth client lifecycle.

## 1. Verified current baseline

### Models (backend/accounts/models.py)
- Membership: user, business, role, is_active; unique (user, business). No explicit suspension/revocation actor, reason or timestamp.
- Role: optional business (nullable for global roles), name, code, is_system; unique (business, code). No description or immutable-code guard.
- Permission: globally unique code and descriptive name.
- RolePermission: role + permission, unique pair.
- Invitation: business, email, role, invited_by, UUID token, status (PENDING/ACCEPTED/EXPIRED/REVOKED); unique (business, email). The target design binds each invitation to an existing `accounts.User` through `invited_user`; email is only a lookup/display snapshot, never the authorization identity.

### Application composition
- accounts.composition exposes business onboarding, tenant resolution, membership read models, registration and profile use cases.
- It does not expose invitation, membership write, role CRUD, role-permission mutation or member revocation use cases.
- DjangoMembershipReadRepository resolves active membership and role permission codes to DTOs.
- Business onboarding initializes system roles and permission catalog transactionally; owner receives the complete current PermissionCode set.
- RBACInitializer is idempotent and preserves custom roles/extra grants; reserved system role codes are guarded.
- Current PermissionCode catalog has employees.view and employees.create, but no dedicated permission-management or role-management codes.

### Admin
- Membership, Role, RolePermission and Invitation are registered with Django Admin.
- Their current ModelAdmin classes do not disable direct add/change/delete. This bypasses any future lifecycle service and does not provide domain-level audit.
- Admin is a platform operator surface, not a suitable employee-management API or MCP capability.

### Consequences
- The models are a starting point, not a complete employee lifecycle.
- Raw UUID invitation token is stored directly; no expiry is enforced by the model.
- A role may be global (business=NULL) or business-specific; assignment must prove the role belongs to the target business or is an explicitly approved system role.
- A unique membership means re-invitation must reactivate/update a prior membership rather than create a duplicate.
- No branch/warehouse scope exists on Membership today. Do not claim branch-scoped RBAC in the first version.

## 2. Target lifecycle

### Invite (in-app, account-targeted)
1. An authenticated active business member requests an invitation through trusted tenant context.
2. Require `employees.create`; initially restrict invitation and role assignment to OWNER.
3. Resolve the recipient to an existing EatHub `User` account. Email may be used as a lookup input, but the persisted authorization target is `invited_user_id`, not an email string.
4. Do not create invitations for unknown email addresses and do not send email. Return a neutral not-found response that does not enable account enumeration to unauthorized callers.
5. Verify the selected role belongs to the target business and is assignable; never invite into OWNER or platform roles.
6. Create a PENDING invitation visible only to the invited account and authorized business administrators. Set explicit expiry, inviter and audit event in one transaction.
7. Enforce at most one pending invitation for a given (business, invited_user); serialize concurrent create/re-invite operations with row/unique constraint handling.
8. The notification/inbox is an in-product surface. It must not expose invitation records to other accounts, even if they guess invitation IDs.

### Accept / decline through EatHub MCP
1. The caller must be authenticated as an EatHub User. The server derives recipient identity from the verified access-token principal; never accept a user ID supplied by the model/client as the acting identity.
2. List pending invitations with `invited_user_id = authenticated_user.id`. Accept/decline operations lock the invitation and re-check the same recipient binding.
3. No invitation bearer token or email verification step is needed: the authorization proof is the authenticated account identity matching `invited_user_id`.
4. Require PENDING, not expired, business active, and role still assignable.
5. Lock invitation and relevant business/membership rows in a documented order.
6. Upsert/reactivate the unique (user, business) membership; never create a second membership.
7. Mark invitation ACCEPTED, record accepted_by/accepted_at and transition atomically. A replay returns a generic invalid/consumed response and does not mutate membership.
8. Declining transitions PENDING to REVOKED/DECLINED (prefer a dedicated DECLINED status if product semantics require distinguishing it from administrator revocation), records actor/time, and cannot be replayed.
9. Re-check tenant/role state at acceptance; an invitation is not a permanent authorization grant.

### Revoke invitation
- Only authorized business administrators may revoke a pending invitation.
- Lock invitation, transition PENDING → REVOKED, record actor/reason/time.
- Expired, accepted, declined and revoked invitations cannot be revived; create a new invitation.

### Suspend / reactivate / remove member
- OWNER can suspend/reactivate non-owner members.
- Prevent suspension/removal of the last active OWNER.
- Do not allow an actor to suspend/remove themselves if doing so would leave no active OWNER.
- Owner transfer is a distinct, explicitly confirmed operation: atomically grant OWNER to the successor and demote/revoke the previous owner, with audit.
- Revocation must take effect on the next request/tool invocation because tenant context and permission codes are resolved from persisted state each time.
- Keep membership row for audit/history; prefer is_active=False/status over destructive delete.

### Roles and permission assignments
- Business custom roles only; immutable, namespaced role code generated server-side.
- System roles are provisioned by RBACInitializer and cannot be deleted or have their code/identity changed through ordinary APIs.
- OWNER role grants remain controlled by the system; never let a custom role acquire OWNER by code collision.
- Permission catalog is global and server-defined. Clients may assign only known allowlisted PermissionCode values.
- Role permission changes require a dedicated permission (proposed employees.roles.manage) and explicit confirmation.
- Prevent privilege escalation: an actor cannot grant permissions they do not themselves possess; first implementation can restrict all role/permission changes to OWNER.
- Protect against removing the final OWNER grant or creating a role with more authority than the actor can delegate.
- Update role grants transactionally; changes become effective immediately because authorization reads current RolePermission rows.

## 3. Schema changes proposed

Use a new migration with a backward-compatible transition:
- Invitation: nullable `invited_user` FK during compatibility migration, expires_at, accepted_by, accepted_at, revoked_by, revoked_at, revocation_reason. Keep legacy email/token columns only for compatibility until callers and deployed data are safely migrated; new invitations must target an existing account. Do not add token-digest or email-delivery timestamps for the account-bound flow.
- Remove raw token only after a data migration invalidates existing pending raw tokens and all callers have moved to digest verification. Never expose token in admin or API serializers.
- Membership: add status or preserve is_active for compatibility; add suspended_at, suspended_by, suspension_reason, updated_by if needed for reliable audit.
- Role: add optional description; protect system role identity and reserved codes at the application boundary and, where practical, DB constraints.
- Audit event: append-only MembershipAuditEvent recording business, actor, target user/membership/role, action, safe before/after summary, request/correlation ID, timestamp. Do not store invitation secrets or unnecessary PII.
- Consider a separate immutable RolePermissionAuditEvent or a shared generic audit table with explicit entity/action schema.
- Branch scoping is a future schema change (e.g. MembershipBranchScope), not silently implied by the current membership model.
- Do not apply this migration until current database inventory and existing pending Invitation rows are inspected and a safe backfill/invalidating strategy is agreed.

## 4. Application boundary and ports

Proposed use cases:
- CreateInvitation
- AcceptInvitation
- RevokeInvitation
- ListBusinessMembers
- ChangeMembershipStatus (suspend/reactivate)
- TransferBusinessOwnership
- CreateBusinessRole
- UpdateBusinessRole
- SetRolePermissions
- GetEffectiveMemberPermissions

Use case DTOs contain scalar identifiers and safe summaries, never Django model instances or token secrets. Django infrastructure adapters own ORM operations, row locks, uniqueness handling and audit persistence. There is no email-delivery port: invitation visibility and response are handled inside the authenticated EatHub account. REST and MCP adapters both call these same use cases; MCP never calls REST endpoints or ORM directly.

## 5. MCP capability contract (future)

Candidate tools (not registered yet):
- members.list — employees.view
- members.invite — employees.create, OWNER-only initially
- members.revoke_invitation — employees.create, OWNER-only initially
- members.suspend / members.reactivate — employees.create, OWNER-only initially
- invitations.list_mine — authenticated account; only invitations whose invited_user is the caller\n- invitations.accept — authenticated account must match invited_user; no bearer token\n- invitations.decline — authenticated account must match invited_user\n- members.accept_invitation — authenticated account must match invited_user; no bearer token
- roles.list — employees.view
- roles.create / roles.update / roles.set_permissions — OWNER-only until delegated role administration is explicitly designed
- members.effective_permissions — self or authorized owner read

Every mutation gets idempotency, audit, bounded inputs, server-derived tenant, current membership re-check, and explicit confirmation for invite/revoke/suspend/role permission/ownership transfer. Never allow the AI model to infer or self-assign authority.

## 6. Required tests before exposure

- Invitation expiry, account-target isolation, one-time acceptance/decline and replay rejection.
- Authenticated account match, cross-account isolation and cross-business isolation.
- Invite role must belong to business; OWNER/system role cannot be assigned by invitation.
- Duplicate invitation behavior and unique membership reactivation.
- Revoked/expired invitation cannot be accepted.
- Business deactivation prevents acceptance.
- Last-owner invariant under suspend/remove/transfer.
- Unauthorized actor, inactive membership, stale role, and attempted privilege escalation.
- RolePermission updates are atomic and immediately reflected by tenant-context resolution.
- Concurrent accept/revoke and concurrent last-owner operations on PostgreSQL using separate connections.
- Audit events contain no raw token or credential.
- MCP integration tests call the same use case and verify tenant and PermissionCode enforcement.

## 7. Implementation order

1. Inspect deployed DB state and current invitation data; decide token migration/backfill.
2. Implement audit models and account-targeted invitation lifecycle.
3. Implement invitation and membership write use cases + Django repositories + in-app invitation inbox.
4. Implement member list/status and owner-transfer invariants.
5. Implement custom roles and permission assignment, initially OWNER-only.
6. Lock down Django Admin direct writes to route changes through the same lifecycle or make these models read-only.
7. Add REST adapter endpoints only where product UX needs them; then register MCP tools against the same use cases.
8. Add PostgreSQL concurrency/security tests and update architecture/capability matrix.

## 8. Non-goals for first release

- Branch/warehouse-scoped membership.
- Arbitrary custom permission creation.
- Platform staff/superuser management through business MCP tools.
- Direct ORM or Django Admin automation.
- Sending raw invitation tokens to logs, analytics or model-visible output.

## 9. Repository integration audit (develop)

The following presentation files were inspected:
- `backend/accounts/urls.py`: exposes registration, login, select-business, me, password change, create-business, business profile/settings and refresh routes. No invitation or employee-management route is registered.
- `backend/accounts/views.py`: exposes the same auth/business flows. No Invitation model import or invitation lifecycle handler is present.
- `backend/accounts/composition.py`: no invitation/member/role write service factory is wired.
- Repository search for Invitation token use, invitation acceptance, invitation email and invitation URL references returned no application call site. The current model and initial migration are the only confirmed token persistence definition in this audit.
- No existing invitation email-delivery adapter or email port was identified by repository search. Email delivery must therefore be introduced as an explicit adapter, not assumed to exist.
- `backend/core/models.py` has a general ActivityLog, but it is not an append-only membership lifecycle audit contract and should not be treated as a substitute without its own security review.

### Migration/data safety gate

The repository source does not reveal the live database's current Invitation row count or whether pending invitations exist in any deployed environment. GitHub source inspection cannot establish production data state. Before any destructive token-field change or migration that invalidates pending invites, an authorized read-only database inventory is required:
- count invitations by status and business;
- identify pending rows and creation ages without selecting or exporting raw token values;
- confirm deployed schema/migration head and backup/restore readiness;
- decide whether pending invites are safely invalidated (no invitation endpoint/call site exists in inspected develop) or require an explicit compatibility transition.

Until that check is performed, implementation must be additive and must not drop or rewrite the existing `token` column. No production database has been queried as part of this audit.
