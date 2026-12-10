"use client";

import { Dialog } from "@base-ui/react/dialog";
import { Search, Users } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, type AdminUsage, type UsageSummary, type User } from "@/lib/api/client";

const currency = new Intl.NumberFormat("en-GB", {
  style: "currency", currency: "NOK", maximumFractionDigits: 4,
});

function formatCost({ total_tokens, unpriced_tokens, estimated_nok }: Pick<
  UsageSummary, "total_tokens" | "unpriced_tokens" | "estimated_nok"
>) {
  if (unpriced_tokens > 0 && unpriced_tokens === total_tokens) return "Unavailable";
  const amount = currency.format(Number(estimated_nok));
  return unpriced_tokens ? `${amount} (partial)` : amount;
}

function UsageOverview({ usage }: { usage: UsageSummary }) {
  return (
    <div className="space-y-1">
      <p className="font-medium">{usage.total_tokens.toLocaleString()} tokens · {formatCost(usage)}</p>
      <p className="text-xs text-muted-foreground">Estimated figures for reference only.</p>
      <p className="text-xs text-muted-foreground">USD 1 = NOK {usage.usd_nok_rate}</p>
      {usage.unpriced_tokens > 0 && (
        <p className="text-xs text-muted-foreground">{usage.unpriced_tokens.toLocaleString()} tokens without a configured price.</p>
      )}
    </div>
  );
}

function AccountFields({ account }: { account?: User }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      <label className="space-y-1 text-sm">
        <span>Display name</span>
        <Input name="display_name" defaultValue={account?.display_name} maxLength={120} required />
      </label>
      <label className="space-y-1 text-sm">
        <span>Username</span>
        <Input name="username" autoComplete={account ? "username" : "off"}
          defaultValue={account?.username} maxLength={254} required />
      </label>
      <label className="space-y-1 text-sm sm:col-span-2">
        <span>Email</span>
        <Input name="email" type="email" autoComplete={account ? "email" : "off"}
          defaultValue={account?.email} maxLength={254} required />
      </label>
    </div>
  );
}

function details(form: FormData) {
  return {
    username: String(form.get("username")),
    email: String(form.get("email")),
    display_name: String(form.get("display_name")),
  };
}

function errorMessage(error: unknown) {
  return error instanceof Error ? error.message : "The request failed.";
}

export function AccountDialog({ user, onUserChange, onClose }: {
  user: User;
  onUserChange: (user: User) => void;
  onClose: () => void;
}) {
  const [usage, setUsage] = useState<UsageSummary>();
  const [usageError, setUsageError] = useState("");
  const [profileError, setProfileError] = useState("");
  const [profileVersion, setProfileVersion] = useState(0);
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    void api.accountUsage(controller.signal).then(setUsage).catch((error) => {
      if (!controller.signal.aborted) setUsageError(errorMessage(error));
    });
    return () => controller.abort();
  }, []);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setSaving(true);
    setProfileError("");
    try {
      onUserChange(await api.updateAccount({
        ...details(form), password: String(form.get("password")) || null,
        current_password: String(form.get("current_password")) || null,
      }));
      setProfileVersion((version) => version + 1);
    } catch (error) {
      setProfileError(errorMessage(error));
    } finally {
      setSaving(false);
    }
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 space-y-6 overflow-y-auto rounded-xl border bg-popover p-5 text-popover-foreground shadow-xl">
          <div className="flex items-center justify-between gap-3">
            <Dialog.Title className="text-lg font-semibold">Account</Dialog.Title>
            <Dialog.Close render={<Button variant="ghost" size="sm" />}>Close</Dialog.Close>
          </div>
          <section className="space-y-2">
            <h2 className="text-sm font-semibold">Personal usage</h2>
            {usage ? <UsageOverview usage={usage} />
              : usageError ? <p role="alert" className="text-sm text-destructive">{usageError}</p>
                : <p role="status" className="text-sm text-muted-foreground">Loading usage…</p>}
          </section>
          <form onSubmit={(event) => void save(event)} className="space-y-3 border-t pt-4">
            <h2 className="text-sm font-semibold">Profile</h2>
            <fieldset key={profileVersion} disabled={saving} className="space-y-3">
              <AccountFields account={user} />
              <div className="grid gap-3 sm:grid-cols-2">
                <label className="space-y-1 text-sm">
                  <span>Current password</span>
                  <Input name="current_password" type="password" autoComplete="current-password" maxLength={1024} />
                </label>
                <label className="space-y-1 text-sm">
                  <span>New password</span>
                  <Input name="password" type="password" autoComplete="new-password" minLength={8} maxLength={1024} />
                </label>
              </div>
            </fieldset>
            {profileError && <p role="alert" className="text-sm text-destructive">{profileError}</p>}
            {!!profileVersion && !profileError && <p role="status" className="text-sm text-muted-foreground">Profile saved.</p>}
            <Button type="submit" disabled={saving}>{saving ? "Saving…" : "Save profile"}</Button>
          </form>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

export function UserManagementDialog({ onClose }: { onClose: () => void }) {
  const [report, setReport] = useState<AdminUsage>();
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selected, setSelected] = useState<{ id: string; action: "password" | "delete" }>();
  const [query, setQuery] = useState("");
  const [adding, setAdding] = useState(false);
  const search = query.trim().toLowerCase();
  const matches = report?.users.filter((account) => [account.username, account.email, account.display_name]
    .some((value) => value?.toLowerCase().includes(search))) ?? [];
  const active = report?.users.filter((account) => account.is_active).length ?? 0;
  const disabled = report?.users.filter((account) => !account.is_active && !account.is_deleted).length ?? 0;

  useEffect(() => {
    const controller = new AbortController();
    void api.adminUsage(controller.signal).then(setReport).catch((error) => {
      if (!controller.signal.aborted) setError(errorMessage(error));
    });
    return () => controller.abort();
  }, []);

  async function changeAccount(action: () => Promise<void>) {
    setBusy(true);
    setError("");
    try {
      await action();
      setReport(await api.adminUsage());
    } catch (error) {
      setError(errorMessage(error));
    } finally {
      setBusy(false);
    }
  }

  function addAccount(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const element = event.currentTarget;
    const form = new FormData(element);
    void changeAccount(async () => {
      await api.createAccount({ ...details(form), password: String(form.get("password")) });
      element.reset();
      setAdding(false);
    });
  }

  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) onClose(); }}>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 flex max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-3xl -translate-x-1/2 -translate-y-1/2 flex-col overflow-hidden rounded-xl border bg-popover text-popover-foreground shadow-xl">
          <header className="flex items-center gap-3 border-b px-4 py-4 sm:px-6">
            <div className="grid size-10 shrink-0 place-items-center rounded-lg bg-primary/10 text-primary"><Users size={20} /></div>
            <Dialog.Title className="min-w-0 flex-1 truncate text-lg font-semibold">User management</Dialog.Title>
            <Dialog.Close render={<Button variant="ghost" size="sm" />}>Close</Dialog.Close>
          </header>
          <div className="min-h-0 space-y-4 overflow-y-auto p-4 sm:p-6">
            {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
            {report ? (
              <>
                <div className="grid gap-3 sm:grid-cols-2">
                  <section className="space-y-2 rounded-lg border bg-muted/20 p-3">
                    <h2 className="text-sm font-medium">Accounts</h2>
                    <dl className="flex flex-wrap gap-x-4 gap-y-1 text-sm">
                      <div><dt className="text-xs text-muted-foreground">Total</dt><dd>{report.users.length}</dd></div>
                      <div><dt className="text-xs text-muted-foreground">Active</dt><dd>{active}</dd></div>
                      <div><dt className="text-xs text-muted-foreground">Disabled</dt><dd>{disabled}</dd></div>
                    </dl>
                  </section>
                  <section className="space-y-2 rounded-lg border bg-muted/20 p-3">
                    <h2 className="text-sm font-medium">Site usage</h2>
                    <UsageOverview usage={report} />
                  </section>
                </div>
                <div className="flex flex-wrap items-center gap-2">
                  <label className="flex min-w-0 flex-1 basis-48 items-center gap-2 rounded-lg border px-3">
                    <Search size={16} className="shrink-0 text-muted-foreground" />
                    <input className="h-9 w-full min-w-0 outline-none" aria-label="Search users"
                      placeholder="Search users" value={query} onChange={(event) => setQuery(event.target.value)} />
                  </label>
                  <Button variant={adding ? "outline" : "default"} onClick={() => setAdding(!adding)}>
                    {adding ? "Cancel" : "Add user"}
                  </Button>
                </div>
                {adding && <form onSubmit={addAccount} className="rounded-lg border p-3">
                  <fieldset disabled={busy} className="space-y-3">
                    <AccountFields />
                    <label className="block space-y-1 text-sm">
                      <span>Initial password</span>
                      <Input name="password" type="password" autoComplete="new-password" minLength={8} maxLength={1024} required />
                    </label>
                    <Button type="submit">Create user</Button>
                  </fieldset>
                </form>}
                {matches.length > 0 ? <ul className="divide-y overflow-hidden rounded-lg border">
                  {matches.map((account) => {
                    const name = account.username ?? account.display_name;
                    const status = account.is_deleted ? "Deleted" : account.is_active ? "Active" : "Disabled";
                    const action = selected?.id === account.id ? selected.action : undefined;
                    return (
                      <li key={account.id} className="space-y-2 p-3 text-sm">
                        <div className="flex flex-wrap items-center gap-2 sm:gap-3">
                          <div className="min-w-0 flex-1 basis-40">
                            <p className="truncate font-medium" title={name}>{name}</p>
                            <p className="truncate text-xs text-muted-foreground" title={account.email}>{account.email}</p>
                            <p className="text-xs text-muted-foreground">{account.total_tokens.toLocaleString()} tokens · {formatCost(account)}</p>
                          </div>
                          <span className="rounded bg-muted px-2 py-1 text-xs">{account.role === "admin" ? "Admin" : status}</span>
                          {account.role === "user" && !account.is_deleted && <div className="flex flex-wrap gap-1">
                            <Button variant="outline" size="sm" disabled={busy} onClick={() => void changeAccount(
                              () => api.manageAccount(account.id, { is_active: !account.is_active }),
                            )}>{account.is_active ? "Disable" : "Enable"}</Button>
                            <Button variant="outline" size="sm" disabled={busy}
                              onClick={() => setSelected({ id: account.id, action: "password" })}>Reset password</Button>
                            <Button variant="ghost" size="sm" disabled={busy}
                              onClick={() => setSelected({ id: account.id, action: "delete" })}>Delete</Button>
                          </div>}
                        </div>
                        {action === "password" && <form className="flex flex-wrap items-end gap-2 rounded-lg bg-muted/30 p-2"
                          onSubmit={(event) => {
                            event.preventDefault();
                            const password = String(new FormData(event.currentTarget).get("password"));
                            void changeAccount(async () => {
                              await api.manageAccount(account.id, { password });
                              setSelected(undefined);
                            });
                          }}>
                          <label className="min-w-0 flex-1 basis-40 space-y-1 text-xs">New password
                            <Input name="password" type="password" autoComplete="new-password" minLength={8} maxLength={1024} required />
                          </label>
                          <Button size="sm" type="submit" disabled={busy}>Save password</Button>
                          <Button size="sm" type="button" variant="ghost" onClick={() => setSelected(undefined)}>Cancel</Button>
                        </form>}
                        {action === "delete" && <div className="flex flex-wrap items-center gap-2 rounded-lg bg-muted/30 p-2">
                          <span className="flex-1">Delete this account?</span>
                          <Button size="sm" variant="ghost" onClick={() => setSelected(undefined)}>Cancel</Button>
                          <Button size="sm" variant="destructive" disabled={busy} onClick={() => void changeAccount(async () => {
                            await api.deleteAccount(account.id);
                            setSelected(undefined);
                          })}>Confirm deletion</Button>
                        </div>}
                      </li>
                    );
                  })}
                </ul> : <p className="text-sm text-muted-foreground">No matching users.</p>}
              </>
            ) : !error && <p role="status" className="text-sm text-muted-foreground">Loading users…</p>}
          </div>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
