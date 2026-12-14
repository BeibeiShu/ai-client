import { LogOut, Settings, UserRound, UserRoundPlus, Users } from "lucide-react";

import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/dropdown-menu";
import type { SignedInAccount } from "@/lib/api/client";

export function SidebarAccountMenu({ username, openAccount, openSettings, openUserManagement, logout, loggingOut, signedInAccounts, switchAccount, switchingAccount }: {
  username: string;
  openAccount: () => void;
  openSettings: () => void;
  openUserManagement?: () => void;
  logout: () => void;
  loggingOut: boolean;
  signedInAccounts: SignedInAccount[];
  switchAccount: (accountId: string) => void;
  switchingAccount: boolean;
}) {
  const status = loggingOut ? "Signing out…" : switchingAccount ? "Switching account…" : null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger
        render={<Button variant="ghost" className="h-11 w-full min-w-0 justify-start gap-2 px-2" />}
        disabled={Boolean(status)}
        title={username}
        aria-label={status ?? `Account and settings for ${username}`}
      >
        <span aria-hidden="true" className="grid size-7 shrink-0 place-items-center rounded-full bg-muted text-xs font-semibold">
          {username.slice(0, 1).toUpperCase()}
        </span>
        <span className="min-w-0 flex-1 truncate text-left">{status ?? username}</span>
        <Settings aria-hidden="true" className="text-muted-foreground" />
      </DropdownMenuTrigger>
      <DropdownMenuContent side="top">
        <DropdownMenuItem onClick={openAccount} aria-haspopup="dialog"><UserRound /> Account</DropdownMenuItem>
        <DropdownMenuItem onClick={openSettings} aria-haspopup="dialog"><Settings /> Settings</DropdownMenuItem>
        {openUserManagement && (
          <DropdownMenuItem onClick={openUserManagement} aria-haspopup="dialog"><Users /> User management</DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        {signedInAccounts.map((account) => (
          <DropdownMenuItem key={account.id} aria-label={`Switch to ${account.username}`} onClick={() => switchAccount(account.id)}>
            <UserRound /> <span className="truncate">{account.username}</span>
          </DropdownMenuItem>
        ))}
        <DropdownMenuItem onClick={() => window.location.assign("/login?add=1")}><UserRoundPlus /> Add account</DropdownMenuItem>
        <DropdownMenuItem onClick={logout}><LogOut /> Sign out</DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}
