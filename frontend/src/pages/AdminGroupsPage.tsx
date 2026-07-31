import { FormEvent, useEffect, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import AdminNav from "../components/AdminNav";
import * as api from "../api/client";
import {
  AddMembersResult,
  ExperimentAccess,
  Group,
  GroupDetail,
  Invitation,
  JoinRequest,
  Lab,
  LabAccessPolicy,
  Quota,
} from "../api/types";
import { useToast } from "../context/ToastContext";
import { formatDuration } from "../components/Charts";

function formatMoment(iso: string | null): string {
  if (!iso) return "—";
  return new Date(`${iso}Z`).toLocaleString();
}

/** Turn the server's add/remove result into one sentence, including the
 *  identifiers that matched nobody - a silent skip there is why someone
 *  later reports they cannot see the lab. */
function describe(result: AddMembersResult): string {
  const parts: string[] = [];
  if (result.added.length) parts.push(`added ${result.added.length}`);
  if (result.already_members.length) parts.push(`${result.already_members.length} already in`);
  if (result.unknown.length) parts.push(`no account for: ${result.unknown.join(", ")}`);
  return parts.join(" · ") || "Nothing to do";
}

export default function AdminGroupsPage() {
  const { showError, showSuccess } = useToast();

  const [groups, setGroups] = useState<Group[]>([]);
  const [labs, setLabs] = useState<Lab[]>([]);
  // Every grant on the installation, not just the selected group's - the
  // board list above needs to name who is in, and that question is about
  // the board rather than about whichever group happens to be open.
  const [quotas, setQuotas] = useState<Quota[]>([]);
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [requests, setRequests] = useState<JoinRequest[]>([]);
  const [experiments, setExperiments] = useState<ExperimentAccess[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
  // Which board's group picker is expanded. One at a time - four boards
  // times a dozen courses of permanently-visible checkboxes would bury
  // the rest of the page.
  const [accessEditorLabId, setAccessEditorLabId] = useState<number | null>(null);
  const [detail, setDetail] = useState<GroupDetail | null>(null);

  const [newGroupName, setNewGroupName] = useState("");
  const [newGroupParent, setNewGroupParent] = useState("");
  const [memberInput, setMemberInput] = useState("");
  const [instructorInput, setInstructorInput] = useState("");
  const [quotaLab, setQuotaLab] = useState("");
  const [quotaMinutes, setQuotaMinutes] = useState("5");
  const [quotaPriority, setQuotaPriority] = useState("5");
  const [quotaCountsInit, setQuotaCountsInit] = useState(false);
  const [inviteMaxUses, setInviteMaxUses] = useState("");
  const [inviteExpires, setInviteExpires] = useState("");

  async function refreshGroups() {
    try {
      const [list, invites, pending] = await Promise.all([
        api.getGroups(),
        api.getInvitations(),
        api.getJoinRequests(),
      ]);
      setGroups(list);
      setInvitations(invites);
      setRequests(pending);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load groups");
    }
  }

  async function refreshLabs() {
    try {
      const [labList, quotaList] = await Promise.all([api.getLabs(), api.getQuotas()]);
      setLabs(labList);
      setQuotas(quotaList);
    } catch {
      setLabs([]);
      setQuotas([]);
    }
  }

  /** The groups holding a live grant on this board - i.e. exactly who
   *  keeps it once the board is restricted. Members of their subgroups
   *  are in too, since a grant inherits downwards. */
  function groupsWithAccess(labId: number): Quota[] {
    return quotas.filter((quota) => quota.lab_id === labId && quota.enabled);
  }

  async function refreshDetail(id: number) {
    try {
      const [group, access] = await Promise.all([
        api.getGroupDetail(id),
        api.getGroupExperiments(id),
      ]);
      setDetail(group);
      setExperiments(access);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load that group");
    }
  }

  useEffect(() => {
    refreshGroups();
    refreshLabs();
  }, []);

  useEffect(() => {
    if (selectedId !== null) refreshDetail(selectedId);
    else setDetail(null);
  }, [selectedId]);

  async function run(action: () => Promise<unknown>, success: string) {
    try {
      await action();
      showSuccess(success);
      // Labs/quotas too: granting or removing a quota changes who the
      // board list above says is allowed in, and a stale list there is
      // the one that gets acted on by mistake.
      await Promise.all([refreshGroups(), refreshLabs()]);
      if (selectedId !== null) await refreshDetail(selectedId);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
    }
  }

  async function handleCreateGroup(event: FormEvent) {
    event.preventDefault();
    if (!newGroupName.trim()) return;
    const name = newGroupName.trim();
    const parentId = newGroupParent ? Number(newGroupParent) : null;
    setNewGroupName("");
    await run(() => api.createGroup({ name, parent_id: parentId }), `Group "${name}" created`);
  }

  async function handleDeleteGroup(group: Group) {
    if (
      !confirm(
        `Delete "${group.name}"?\n\nMembers keep their accounts and their history; any subgroups become top-level.`,
      )
    )
      return;
    if (selectedId === group.id) setSelectedId(null);
    await run(() => api.deleteGroup(group.id), `Group "${group.name}" deleted`);
  }

  async function handleAddMembers(event: FormEvent) {
    event.preventDefault();
    if (!detail || !memberInput.trim()) return;
    // One per line or comma-separated - a class list pasted from a
    // spreadsheet arrives either way.
    const identifiers = memberInput
      .split(/[\n,;]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    setMemberInput("");
    try {
      const result = await api.addGroupMembers(detail.id, { identifiers });
      showSuccess(describe(result));
      await refreshGroups();
      await refreshDetail(detail.id);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not add those members");
    }
  }

  async function handleAddInstructors(event: FormEvent) {
    event.preventDefault();
    if (!detail || !instructorInput.trim()) return;
    const identifiers = instructorInput
      .split(/[\n,;]+/)
      .map((value) => value.trim())
      .filter(Boolean);
    setInstructorInput("");
    try {
      const result = await api.addGroupInstructors(detail.id, { identifiers });
      showSuccess(describe(result));
      await refreshDetail(detail.id);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not assign those instructors");
    }
  }

  async function handleExperiment(entry: ExperimentAccess) {
    if (!detail) return;
    const key = entry.experiment.key;
    // Asked for only when withholding: the note is shown to the student
    // on the disabled button, and "why can't I click this" with no answer
    // is the support e-mail this whole panel is meant to prevent.
    let reason: string | null = null;
    if (entry.enabled) {
      reason = prompt(
        `Withhold "${entry.experiment.name}" from ${detail.name}.\n\n` +
          `Students in this group will see this on the greyed-out button - ` +
          `"not covered until week 9" saves them asking. Optional.`,
        "",
      );
      if (reason === null) return;
    }
    try {
      const result = await api.setGroupExperiment(detail.id, key, !entry.enabled, reason || null);
      showSuccess(result.message);
      setExperiments(await api.getGroupExperiments(detail.id));
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not change that");
    }
  }

  async function handleDecision(request: JoinRequest, approve: boolean) {
    // Only asked for on a refusal: an approval speaks for itself (they
    // are simply in), while a "no" with no reason is the thing that
    // generates the follow-up e-mail this feature was meant to avoid.
    let note: string | null = null;
    if (!approve) {
      note = prompt(
        `Turning down ${request.username}'s request to join "${request.group_name}".\n\n` +
          `They will see this reason - "wrong term, ask again in April" saves an e-mail. ` +
          `Leave it blank to say nothing.`,
        "",
      );
      // prompt() returns null when cancelled, "" when submitted empty -
      // only the former means "never mind".
      if (note === null) return;
    }
    await run(
      () =>
        approve
          ? api.approveJoinRequest(request.id, null)
          : api.rejectJoinRequest(request.id, note || null),
      approve
        ? `${request.username} added to ${request.group_name}`
        : `${request.username}'s request declined`,
    );
  }

  async function handleOpenForRequests(group: GroupDetail, open: boolean) {
    await run(
      () => api.updateGroup(group.id, { is_open_for_requests: open }),
      open
        ? `"${group.name}" now accepts join requests`
        : `"${group.name}" no longer accepts join requests`,
    );
  }

  async function handleAccessPolicy(lab: Lab, policy: LabAccessPolicy) {
    if (policy === "groups") {
      // The one genuinely destructive direction, so the dialog names the
      // groups that survive it rather than describing the rule and
      // leaving the admin to work out who that is - "only groups with a
      // quota" is not an answer anyone can check at the moment of
      // clicking.
      const keeping = groupsWithAccess(lab.id);
      const roster = keeping.length
        ? `These groups keep it (their subgroups too):\n  · ${keeping
            .map((quota) => quota.group_name)
            .join("\n  · ")}`
        : `NO group is ticked on this board, so restricting it now locks out everyone ` +
          `except admins. Use "Choose groups" first.`;
      if (
        !confirm(
          `Restrict "${lab.name}" to selected groups?\n\n` +
            `Everyone else loses it immediately - users in no group, users in groups ` +
            `that are not ticked, and guests. It also disappears from their ` +
            `Boards page entirely.\n\n${roster}`,
        )
      )
        return;
    }
    try {
      await api.updateLabAccessPolicy(lab.id, policy);
      showSuccess(
        policy === "groups"
          ? `${lab.name} is now restricted to the groups you selected`
          : `${lab.name} is open to everyone again`,
      );
      await refreshLabs();
      if (selectedId !== null) await refreshDetail(selectedId);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Could not change that");
    }
  }

  /** Tick or untick one group on one board.
   *
   *  Access and session length are the same row in the database, so
   *  ticking a group that has never had one has to put a number in it. It
   *  starts at whatever this board already gives everybody, which is what
   *  makes this a pure access change - the group is let in without also
   *  being quietly handed a different session length than they had
   *  yesterday.
   *
   *  Unticking *suspends* the row rather than deleting it. Deleting would
   *  throw away the minutes and priority someone set for that course, and
   *  a checkbox that destroys data when you untick it is not a checkbox
   *  anyone can experiment with - which is the whole point of having one.
   */
  async function apiSetAccess(lab: Lab, group: Group, grant: boolean): Promise<void> {
    const existing = quotas.find(
      (quota) => quota.lab_id === lab.id && quota.group_id === group.id,
    );
    if (grant) {
      if (existing) {
        if (!existing.enabled) await api.updateQuota(existing.id, { enabled: true });
        return;
      }
      await api.createQuota(group.id, {
        lab_id: lab.id,
        time_allowed_seconds: lab.lab_session_duration_seconds ?? 300,
        priority: 5,
      });
      return;
    }
    if (existing?.enabled) await api.updateQuota(existing.id, { enabled: false });
  }

  async function handleSetAccess(lab: Lab, group: Group, grant: boolean) {
    await run(
      () => apiSetAccess(lab, group, grant),
      grant
        ? `${group.name} can now use ${lab.name}`
        : `${group.name} no longer has access to ${lab.name}`,
    );
  }

  /** Every group at once. One refresh at the end rather than one per
   *  group, so ticking twelve courses does not repaint the page twelve
   *  times. */
  async function handleSetAllAccess(lab: Lab, grant: boolean) {
    try {
      for (const group of groups) {
        await apiSetAccess(lab, group, grant);
      }
      showSuccess(
        grant
          ? `Every group can now use ${lab.name}`
          : `No group has access to ${lab.name} any more`,
      );
      await Promise.all([refreshGroups(), refreshLabs()]);
      if (selectedId !== null) await refreshDetail(selectedId);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "That did not work");
      await refreshLabs();
    }
  }

  async function handleCreateQuota(event: FormEvent) {
    event.preventDefault();
    if (!detail || !quotaLab) return;
    await run(
      () =>
        api.createQuota(detail.id, {
          lab_id: Number(quotaLab),
          time_allowed_seconds: Math.round(Number(quotaMinutes) * 60),
          priority: Number(quotaPriority),
          initialization_in_accounting: quotaCountsInit,
        }),
      "Quota saved",
    );
  }

  async function handleCreateInvitation(event: FormEvent) {
    event.preventDefault();
    if (!detail) return;
    await run(
      () =>
        api.createInvitation({
          group_id: detail.id,
          max_uses: inviteMaxUses ? Number(inviteMaxUses) : null,
          // <input type="datetime-local"> yields local wall-clock time with
          // no zone; the API stores UTC, so convert rather than sending the
          // string through and having it read as UTC.
          expires_at: inviteExpires ? new Date(inviteExpires).toISOString().slice(0, 19) : null,
        }),
      "Invitation link created",
    );
    setInviteMaxUses("");
    setInviteExpires("");
  }

  const groupInvitations = invitations.filter((invite) => invite.group_id === selectedId);

  return (
    <main className="mx-auto max-w-7xl px-6 py-8">
      <AdminNav />
      <h2 className="mb-1 text-lg font-semibold">Groups</h2>
      <p className="mb-6 text-sm text-muted-foreground">
        A group is a cohort - a course, or one term of one. Groups nest, and a quota granted to a parent
        applies to everything under it, so "every course gets 5 minutes on the Cyclone V" is one rule
        rather than one per term.
      </p>

      {requests.length > 0 && (
        <div className="mb-6 rounded-lg border-2 border-border bg-card p-4" style={{ borderColor: "var(--warning)" }}>
          <h3 className="mb-1 text-sm font-semibold">
            Join requests ({requests.length})
          </h3>
          <p className="mb-3 text-xs text-muted-foreground">
            People asking to be let into a group. Approving also enrols them, so whatever that group
            is granted below becomes theirs immediately.
          </p>
          <ul className="space-y-2 text-sm">
            {requests.map((request) => (
              <li
                key={request.id}
                className="flex flex-wrap items-start justify-between gap-2 border-b border-border/60 pb-2 last:border-0 last:pb-0"
              >
                <span className="min-w-0">
                  <span className="font-medium">{request.username}</span>{" "}
                  <span className="text-xs text-muted-foreground">{request.email}</span>
                  <span className="text-muted-foreground"> → {request.group_name}</span>
                  {request.message && (
                    <span className="mt-0.5 block text-xs italic text-muted-foreground">
                      "{request.message}"
                    </span>
                  )}
                  <span className="mt-0.5 block text-xs text-muted-foreground">
                    asked {formatMoment(request.created_at)}
                  </span>
                </span>
                <span className="flex shrink-0 gap-2">
                  <Button size="sm" onClick={() => handleDecision(request, true)}>
                    Approve
                  </Button>
                  <Button variant="outline" size="sm" onClick={() => handleDecision(request, false)}>
                    Decline
                  </Button>
                </span>
              </li>
            ))}
          </ul>
        </div>
      )}

      <div className="mb-6 rounded-lg border border-border bg-card p-4">
        <h3 className="mb-1 text-sm font-semibold">Board visibility</h3>
        <p className="mb-3 text-xs text-muted-foreground">
          Every board starts open to anyone with an account, guests included. Restricting one hides it
          from everybody except the groups you tick below - those are the same rows as the session
          times further down, so a group with access always has a session length too.
        </p>
        <ul className="space-y-1 text-sm">
          {labs.map((lab) => {
            const restricted = lab.access_policy === "groups";
            const admitted = groupsWithAccess(lab.id);
            const names = admitted.map((quota) => quota.group_name).join(", ");
            const open = accessEditorLabId === lab.id;
            return (
              <li key={lab.id} className="border-b border-border/60 py-2 last:border-0">
                <div className="flex flex-wrap items-center justify-between gap-2">
                  <span className="flex items-center gap-2">
                    <span className="font-medium">{lab.name}</span>
                    <Badge variant={restricted ? "warning" : "outline"} className="normal-case">
                      {restricted ? "Selected groups only" : "Open to everyone"}
                    </Badge>
                  </span>
                  <span className="flex shrink-0 gap-2">
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => setAccessEditorLabId(open ? null : lab.id)}
                    >
                      {open ? "Done" : `Choose groups (${admitted.length}/${groups.length})`}
                    </Button>
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      onClick={() => handleAccessPolicy(lab, restricted ? "open" : "groups")}
                    >
                      {restricted ? "Open to everyone" : "Restrict to groups"}
                    </Button>
                  </span>
                </div>

                {/* Who is actually in. Without this the toggle above is a
                    rule with no visible consequence - the admin cannot
                    tell from the badge alone whether restricting is safe
                    or about to lock the whole installation out. */}
                <p className="mt-1 text-xs text-muted-foreground">
                  {restricted ? (
                    admitted.length ? (
                      <>
                        Only <span className="text-foreground">{names}</span> (and their subgroups) can
                        see or book this.
                      </>
                    ) : (
                      <span style={{ color: "var(--destructive)" }}>
                        No group is ticked - only admins can use this board right now.
                      </span>
                    )
                  ) : (
                    <>
                      Anyone with an account.
                      {admitted.length
                        ? ` ${names} would keep it if you restricted it.`
                        : " No group is ticked yet, so restricting it now would lock everyone out."}
                    </>
                  )}
                </p>

                {open && (
                  <div className="mt-2 rounded-md border border-border bg-muted/30 p-2">
                    {groups.length ? (
                      <>
                        <div className="mb-2 flex flex-wrap items-center gap-2">
                          <span className="text-xs font-medium">Groups allowed on {lab.name}</span>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-xs"
                            onClick={() => handleSetAllAccess(lab, true)}
                          >
                            Select all
                          </Button>
                          <Button
                            type="button"
                            variant="ghost"
                            size="sm"
                            className="h-6 px-2 text-xs"
                            onClick={() => handleSetAllAccess(lab, false)}
                          >
                            Clear
                          </Button>
                        </div>
                        <div className="grid gap-1 sm:grid-cols-2 lg:grid-cols-3">
                          {groups.map((group) => {
                            const ticked = admitted.some((quota) => quota.group_id === group.id);
                            return (
                              <label
                                key={group.id}
                                className="flex cursor-pointer items-center gap-2 rounded px-1.5 py-1 text-xs hover:bg-muted"
                                style={{ paddingLeft: 6 + group.depth * 12 }}
                              >
                                <input
                                  type="checkbox"
                                  className="cursor-pointer"
                                  checked={ticked}
                                  onChange={(e) => handleSetAccess(lab, group, e.target.checked)}
                                />
                                <span className="truncate">{group.name}</span>
                              </label>
                            );
                          })}
                        </div>
                        <p className="mt-2 text-xs text-muted-foreground">
                          Unticking keeps the group's session time and priority for this board - it
                          only suspends the access, so ticking it again restores the same numbers.
                        </p>
                      </>
                    ) : (
                      <p className="text-xs text-muted-foreground">
                        No groups exist yet - create one below first.
                      </p>
                    )}
                  </div>
                )}
              </li>
            );
          })}
          {!labs.length && <li className="text-muted-foreground">No boards in the catalogue yet.</li>}
        </ul>
      </div>

      <div className="grid gap-6 lg:grid-cols-[320px_1fr]">
        <section className="space-y-4">
          <div className="rounded-lg border border-border bg-card p-4">
            <h3 className="mb-3 text-sm font-semibold">New group</h3>
            <form onSubmit={handleCreateGroup} className="space-y-2">
              <Input
                value={newGroupName}
                onChange={(e) => setNewGroupName(e.target.value)}
                placeholder="e.g. Digitaltechnik 2 2026"
              />
              <select
                className="h-9 w-full rounded-md border border-border bg-card px-2 text-sm"
                value={newGroupParent}
                onChange={(e) => setNewGroupParent(e.target.value)}
              >
                <option value="">No parent (top level)</option>
                {groups.map((group) => (
                  <option key={group.id} value={group.id}>
                    {"— ".repeat(group.depth)}
                    {group.name}
                  </option>
                ))}
              </select>
              <Button type="submit" size="sm" className="w-full">
                Create
              </Button>
            </form>
          </div>

          <div className="rounded-lg border border-border bg-card">
            {groups.map((group) => (
              <button
                key={group.id}
                type="button"
                onClick={() => setSelectedId(group.id)}
                className={`flex w-full items-center justify-between border-b border-border/60 px-3 py-2 text-left text-sm last:border-0 hover:bg-muted/50 ${
                  selectedId === group.id ? "bg-muted" : ""
                }`}
                style={{ paddingLeft: 12 + group.depth * 16 }}
              >
                <span className="truncate">{group.name}</span>
                <span className="ml-2 flex shrink-0 items-center gap-1.5 text-xs text-muted-foreground">
                  {group.pending_request_count > 0 && (
                    <Badge variant="warning">{group.pending_request_count} waiting</Badge>
                  )}
                  {group.total_member_count}
                </span>
              </button>
            ))}
            {!groups.length && (
              <p className="px-3 py-6 text-center text-sm text-muted-foreground">No groups yet.</p>
            )}
          </div>
        </section>

        {detail ? (
          <section className="space-y-4">
            <div className="flex flex-wrap items-start justify-between gap-4 rounded-lg border border-border bg-card p-4">
              <div>
                <h3 className="flex items-center gap-2 text-base font-semibold">
                  {detail.name}
                  {detail.is_open_for_requests && (
                    <Badge variant="secondary" className="normal-case">
                      accepts join requests
                    </Badge>
                  )}
                </h3>
                <p className="text-sm text-muted-foreground">
                  {detail.member_count} member{detail.member_count === 1 ? "" : "s"} directly ·{" "}
                  {detail.total_member_count} including subgroups · created {formatMoment(detail.created_at)}
                </p>
                <p className="mt-1 text-xs text-muted-foreground">
                  {detail.is_open_for_requests
                    ? "Students see this under \"Course groups\" on their Profile page and can ask to join. Requests land at the top of this page - nobody gets in without your approval."
                    : "Not listed anywhere. People get in only by being added here or through an invitation link. Turn on \"Accept join requests\" to let them find it and apply themselves."}
                </p>
              </div>
              <div className="flex shrink-0 gap-2">
                <Button
                  variant="outline"
                  size="sm"
                  onClick={() => handleOpenForRequests(detail, !detail.is_open_for_requests)}
                >
                  {detail.is_open_for_requests ? "Stop accepting requests" : "Accept join requests"}
                </Button>
                <Button
                  variant="outline"
                  size="sm"
                  className="text-destructive hover:text-destructive"
                  onClick={() => handleDeleteGroup(detail)}
                >
                  Delete
                </Button>
              </div>
            </div>

            <div className="grid gap-4 xl:grid-cols-2">
              <div className="rounded-lg border border-border bg-card p-4">
                <h4 className="mb-2 text-sm font-semibold">Members ({detail.members.length})</h4>
                <form onSubmit={handleAddMembers} className="mb-3 space-y-2">
                  <textarea
                    value={memberInput}
                    onChange={(e) => setMemberInput(e.target.value)}
                    rows={2}
                    placeholder="Paste usernames or e-mails, one per line"
                    className="w-full rounded-md border border-border bg-card px-2 py-1.5 text-sm"
                  />
                  <Button type="submit" size="sm">
                    Add members
                  </Button>
                </form>
                <ul className="max-h-64 space-y-1 overflow-y-auto text-sm">
                  {detail.members.map((member) => (
                    <li key={member.user_id} className="flex items-center justify-between gap-2">
                      <span className="truncate">
                        {member.username}
                        <span className="ml-1 text-xs text-muted-foreground">{member.email}</span>
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="shrink-0 text-destructive hover:text-destructive"
                        onClick={() =>
                          run(
                            () => api.removeGroupMember(detail.id, member.user_id),
                            `${member.username} removed`,
                          )
                        }
                      >
                        Remove
                      </Button>
                    </li>
                  ))}
                  {!detail.members.length && (
                    <li className="text-muted-foreground">Nobody enrolled yet.</li>
                  )}
                </ul>
              </div>

              <div className="rounded-lg border border-border bg-card p-4">
                <h4 className="mb-2 text-sm font-semibold">Instructors ({detail.instructors.length})</h4>
                <p className="mb-2 text-xs text-muted-foreground">
                  Instructors see this group's sessions, statistics and submissions - and nothing else.
                  Assigning someone here promotes their account to the instructor role.
                </p>
                <form onSubmit={handleAddInstructors} className="mb-3 flex gap-2">
                  <Input
                    value={instructorInput}
                    onChange={(e) => setInstructorInput(e.target.value)}
                    placeholder="username or e-mail"
                    className="h-9"
                  />
                  <Button type="submit" size="sm">
                    Assign
                  </Button>
                </form>
                <ul className="space-y-1 text-sm">
                  {detail.instructors.map((instructor) => (
                    <li key={instructor.user_id} className="flex items-center justify-between gap-2">
                      <span className="truncate">{instructor.username}</span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="shrink-0"
                        onClick={() =>
                          run(
                            () => api.removeGroupInstructor(detail.id, instructor.user_id),
                            `${instructor.username} unassigned`,
                          )
                        }
                      >
                        Unassign
                      </Button>
                    </li>
                  ))}
                  {!detail.instructors.length && (
                    <li className="text-muted-foreground">No instructor assigned.</li>
                  )}
                </ul>
              </div>
            </div>

            <div className="rounded-lg border border-border bg-card p-4">
              <h4 className="mb-1 text-sm font-semibold">Session time &amp; queue priority</h4>
              <p className="mb-3 text-xs text-muted-foreground">
                How long this group's members get on a board, and who's served first. No quota means the
                global default applies. If a board above is restricted, adding a quota here is also what
                lets this group in at all.
              </p>

              <form onSubmit={handleCreateQuota} className="mb-3 flex flex-wrap items-end gap-2">
                <label className="text-xs text-muted-foreground">
                  Board
                  <select
                    className="mt-1 block h-9 rounded-md border border-border bg-card px-2 text-sm text-foreground"
                    value={quotaLab}
                    onChange={(e) => setQuotaLab(e.target.value)}
                    required
                  >
                    <option value="">Select…</option>
                    {labs.map((lab) => (
                      <option key={lab.id} value={lab.id}>
                        {lab.name}
                      </option>
                    ))}
                  </select>
                </label>
                <label className="text-xs text-muted-foreground">
                  Minutes
                  <Input
                    type="number"
                    min="0.5"
                    step="0.5"
                    value={quotaMinutes}
                    onChange={(e) => setQuotaMinutes(e.target.value)}
                    className="mt-1 h-9 w-24"
                  />
                </label>
                <label className="text-xs text-muted-foreground">
                  Priority
                  <Input
                    type="number"
                    min="0"
                    max="100"
                    value={quotaPriority}
                    onChange={(e) => setQuotaPriority(e.target.value)}
                    className="mt-1 h-9 w-24"
                  />
                </label>
                <label className="flex items-center gap-1.5 pb-2 text-xs text-muted-foreground">
                  <input
                    type="checkbox"
                    checked={quotaCountsInit}
                    onChange={(e) => setQuotaCountsInit(e.target.checked)}
                  />
                  bill setup time
                </label>
                <Button type="submit" size="sm">
                  Add quota
                </Button>
              </form>
              <p className="mb-3 text-xs text-muted-foreground">
                Lower priority number goes first. If a member is in more than one group with a quota on
                this board, the most generous one wins. "Bill setup time" charges the seconds spent
                programming the FPGA against the user's own time - only worth it where the board is
                contended enough that setup time is a real cost.
              </p>

              <ul className="space-y-1 text-sm">
                {detail.quotas.map((quota) => {
                  const grantsAccess = quota.lab_access_policy === "groups";
                  return (
                    <li
                      key={quota.id}
                      className="flex flex-wrap items-center justify-between gap-2"
                      style={{ opacity: quota.enabled ? 1 : 0.55 }}
                    >
                      <span>
                        <span className="font-medium">{quota.lab_name}</span>{" "}
                        <span className="text-muted-foreground">
                          {formatDuration(quota.time_allowed_seconds)} · priority {quota.priority}
                          {quota.initialization_in_accounting ? " · setup billed" : ""}
                        </span>{" "}
                        {grantsAccess && (
                          <Badge
                            variant={quota.enabled ? "success" : "outline"}
                            className="ml-1 normal-case"
                          >
                            {quota.enabled ? "grants access" : "access suspended"}
                          </Badge>
                        )}
                      </span>
                      <span className="flex shrink-0 items-center gap-2">
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() =>
                            run(
                              () => api.updateQuota(quota.id, { enabled: !quota.enabled }),
                              quota.enabled
                                ? `${quota.lab_name} suspended for this group`
                                : `${quota.lab_name} re-enabled for this group`,
                            )
                          }
                        >
                          {quota.enabled ? "Suspend" : "Enable"}
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          className="text-destructive hover:text-destructive"
                          onClick={() => run(() => api.deleteQuota(quota.id), "Quota removed")}
                        >
                          Remove
                        </Button>
                      </span>
                    </li>
                  );
                })}
                {!detail.quotas.length && (
                  <li className="text-muted-foreground">
                    No quota - the global default applies to this group, and it cannot use any board
                    that has been restricted to selected groups.
                  </li>
                )}
              </ul>
            </div>

            <div className="rounded-lg border border-border bg-card p-4">
              <h4 className="mb-1 text-sm font-semibold">Experiments allowed</h4>
              <p className="mb-3 text-xs text-muted-foreground">
                Separate from board access above: a group let onto a board can still be kept off one
                specific experiment on it. A restriction here follows the experiment to every board it
                appears on.
              </p>

              <ul className="space-y-2 text-sm">
                {experiments.map((entry) => {
                  const inherited = entry.inherited_from_group_id !== null;
                  return (
                    <li
                      key={entry.experiment.key}
                      className="flex flex-wrap items-start justify-between gap-2 border-b border-border/60 pb-2 last:border-0 last:pb-0"
                    >
                      <span className="min-w-0" style={{ opacity: entry.enabled ? 1 : 0.6 }}>
                        <span className="flex flex-wrap items-center gap-2 font-medium">
                          {entry.experiment.name}
                          {!entry.enabled && (
                            <Badge variant="outline" className="normal-case">
                              {inherited
                                ? `off via ${entry.inherited_from_group_name}`
                                : "withheld"}
                            </Badge>
                          )}
                        </span>
                        <span className="block text-xs text-muted-foreground">
                          {entry.experiment.description} · {entry.experiment.boards}
                        </span>
                        {entry.reason && (
                          <span className="mt-0.5 block text-xs italic text-muted-foreground">
                            Students are told: {entry.reason}
                          </span>
                        )}
                      </span>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="shrink-0"
                        // A block inherited from a parent course cannot be
                        // lifted from here - the row belongs to that group,
                        // and a button that silently did nothing would be
                        // worse than one that is plainly unavailable.
                        disabled={inherited}
                        title={
                          inherited
                            ? `Withheld by ${entry.inherited_from_group_name} - change it on that group`
                            : undefined
                        }
                        onClick={() => handleExperiment(entry)}
                      >
                        {entry.enabled ? "Withhold" : "Enable"}
                      </Button>
                    </li>
                  );
                })}
                {!experiments.length && (
                  <li className="text-muted-foreground">No experiments in the catalogue.</li>
                )}
              </ul>
            </div>

            <div className="rounded-lg border border-border bg-card p-4">
              <h4 className="mb-1 text-sm font-semibold">Invitation links</h4>
              <p className="mb-3 text-xs text-muted-foreground">
                Anyone opening the link joins this group - registering through it if they have no account
                yet. The link is the credential, so give it an expiry or a use limit.
              </p>

              <form onSubmit={handleCreateInvitation} className="mb-3 flex flex-wrap items-end gap-2">
                <label className="text-xs text-muted-foreground">
                  Max uses (blank = unlimited)
                  <Input
                    type="number"
                    min="1"
                    value={inviteMaxUses}
                    onChange={(e) => setInviteMaxUses(e.target.value)}
                    className="mt-1 h-9 w-40"
                  />
                </label>
                <label className="text-xs text-muted-foreground">
                  Expires (blank = never)
                  <Input
                    type="datetime-local"
                    value={inviteExpires}
                    onChange={(e) => setInviteExpires(e.target.value)}
                    className="mt-1 h-9 w-56"
                  />
                </label>
                <Button type="submit" size="sm">
                  Create link
                </Button>
              </form>

              <ul className="space-y-2 text-sm">
                {groupInvitations.map((invite) => (
                  <li key={invite.id} className="rounded border border-border p-2">
                    <div className="flex flex-wrap items-center gap-2">
                      <code className="min-w-0 flex-1 truncate text-xs">{invite.url}</code>
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          navigator.clipboard?.writeText(invite.url);
                          showSuccess("Link copied");
                        }}
                      >
                        Copy
                      </Button>
                      {invite.is_active && (
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => run(() => api.disableInvitation(invite.id), "Invitation disabled")}
                        >
                          Disable
                        </Button>
                      )}
                      <Button
                        type="button"
                        variant="outline"
                        size="sm"
                        className="text-destructive hover:text-destructive"
                        onClick={() => run(() => api.deleteInvitation(invite.id), "Invitation revoked")}
                      >
                        Delete
                      </Button>
                    </div>
                    <p className="mt-1 text-xs text-muted-foreground">
                      {invite.is_usable ? "active" : "not usable"} · used {invite.uses_count}
                      {invite.max_uses ? ` / ${invite.max_uses}` : ""} ·{" "}
                      {invite.expires_at ? `expires ${formatMoment(invite.expires_at)}` : "no expiry"}
                    </p>
                  </li>
                ))}
                {!groupInvitations.length && (
                  <li className="text-muted-foreground">No links for this group.</li>
                )}
              </ul>
            </div>
          </section>
        ) : (
          <section className="rounded-lg border border-dashed border-border p-10 text-center text-sm text-muted-foreground">
            Select a group to manage its members, instructors, quotas and invitation links.
          </section>
        )}
      </div>
    </main>
  );
}
