import { FormEvent, useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import AdminNav from "../components/AdminNav";
import * as api from "../api/client";
import { AddMembersResult, Group, GroupDetail, Invitation, Lab } from "../api/types";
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
  const [invitations, setInvitations] = useState<Invitation[]>([]);
  const [selectedId, setSelectedId] = useState<number | null>(null);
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
      const [list, invites] = await Promise.all([api.getGroups(), api.getInvitations()]);
      setGroups(list);
      setInvitations(invites);
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load groups");
    }
  }

  async function refreshDetail(id: number) {
    try {
      setDetail(await api.getGroupDetail(id));
    } catch (err) {
      showError(err instanceof api.ApiError ? err.message : "Failed to load that group");
    }
  }

  useEffect(() => {
    refreshGroups();
    api.getLabs().then(setLabs).catch(() => setLabs([]));
  }, []);

  useEffect(() => {
    if (selectedId !== null) refreshDetail(selectedId);
    else setDetail(null);
  }, [selectedId]);

  async function run(action: () => Promise<unknown>, success: string) {
    try {
      await action();
      showSuccess(success);
      await refreshGroups();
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
                <span className="ml-2 shrink-0 text-xs text-muted-foreground">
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
            <div className="flex items-start justify-between gap-4 rounded-lg border border-border bg-card p-4">
              <div>
                <h3 className="text-base font-semibold">{detail.name}</h3>
                <p className="text-sm text-muted-foreground">
                  {detail.member_count} member{detail.member_count === 1 ? "" : "s"} directly ·{" "}
                  {detail.total_member_count} including subgroups · created {formatMoment(detail.created_at)}
                </p>
              </div>
              <Button variant="outline" size="sm" onClick={() => handleDeleteGroup(detail)}>
                Delete
              </Button>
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
                      <button
                        type="button"
                        className="shrink-0 text-xs text-muted-foreground hover:text-foreground"
                        onClick={() =>
                          run(
                            () => api.removeGroupMember(detail.id, member.user_id),
                            `${member.username} removed`,
                          )
                        }
                      >
                        remove
                      </button>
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
                      <button
                        type="button"
                        className="shrink-0 text-xs text-muted-foreground hover:text-foreground"
                        onClick={() =>
                          run(
                            () => api.removeGroupInstructor(detail.id, instructor.user_id),
                            `${instructor.username} unassigned`,
                          )
                        }
                      >
                        unassign
                      </button>
                    </li>
                  ))}
                  {!detail.instructors.length && (
                    <li className="text-muted-foreground">No instructor assigned.</li>
                  )}
                </ul>
              </div>
            </div>

            <div className="rounded-lg border border-border bg-card p-4">
              <h4 className="mb-1 text-sm font-semibold">Board quotas</h4>
              <p className="mb-3 text-xs text-muted-foreground">
                How long this group's members get on a board, and who wins the queue. Without a quota
                everyone gets the global default. Where several apply, the most generous one wins - being
                added to a second course must never shorten someone's sessions.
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
                Lower priority number goes first. "Bill setup time" counts the seconds spent programming
                the FPGA over JTAG against the user's own time - worth turning on only where the board is
                contended enough that holding it is the real cost.
              </p>

              <ul className="space-y-1 text-sm">
                {detail.quotas.map((quota) => (
                  <li key={quota.id} className="flex items-center justify-between gap-2">
                    <span>
                      <span className="font-medium">{quota.lab_name}</span>{" "}
                      <span className="text-muted-foreground">
                        {formatDuration(quota.time_allowed_seconds)} · priority {quota.priority}
                        {quota.initialization_in_accounting ? " · setup billed" : ""}
                      </span>
                    </span>
                    <button
                      type="button"
                      className="shrink-0 text-xs text-muted-foreground hover:text-foreground"
                      onClick={() => run(() => api.deleteQuota(quota.id), "Quota removed")}
                    >
                      remove
                    </button>
                  </li>
                ))}
                {!detail.quotas.length && (
                  <li className="text-muted-foreground">
                    No quota - the global default applies to this group.
                  </li>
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
                      <button
                        type="button"
                        className="text-xs text-primary hover:underline"
                        onClick={() => {
                          navigator.clipboard?.writeText(invite.url);
                          showSuccess("Link copied");
                        }}
                      >
                        copy
                      </button>
                      {invite.is_active && (
                        <button
                          type="button"
                          className="text-xs text-muted-foreground hover:text-foreground"
                          onClick={() => run(() => api.disableInvitation(invite.id), "Invitation disabled")}
                        >
                          disable
                        </button>
                      )}
                      <button
                        type="button"
                        className="text-xs text-muted-foreground hover:text-foreground"
                        onClick={() => run(() => api.deleteInvitation(invite.id), "Invitation revoked")}
                      >
                        delete
                      </button>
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
