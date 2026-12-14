"use client";

import { Suspense, useState, type FormEvent } from "react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { api, ApiError, notifyAccountSessionChange } from "@/lib/api/client";

export default function Login() {
  return <Suspense><LoginForm /></Suspense>;
}

function LoginForm() {
  const addingAccount = useSearchParams().get("add") === "1";
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const fields = new FormData(event.currentTarget);
    setPending(true);
    setError("");
    try {
      await api.login(String(fields.get("username")), String(fields.get("password")));
      notifyAccountSessionChange();
      window.location.replace("/");
    } catch (error) {
      setError(error instanceof ApiError ? error.message : "Could not reach the server. Try again.");
      setPending(false);
    }
  }

  return (
    <main className="grid min-h-dvh place-items-center bg-muted/40 px-4 py-8">
      <Card aria-labelledby="login-title" className="w-full max-w-sm p-6 sm:p-8">
        <h1 id="login-title" className="mb-6 text-xl font-semibold tracking-tight">
          {addingAccount ? "Add an account" : "Sign in to AI Client"}
        </h1>
        {/* Browser autofill can annotate the form and its fields before hydration. */}
        <form className="space-y-4" onSubmit={signIn} suppressHydrationWarning>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>Username</span>
            <Input name="username" autoComplete="username" autoCapitalize="none" required disabled={pending} suppressHydrationWarning />
          </label>
          <label className="block space-y-1.5 text-sm font-medium">
            <span>Password</span>
            <Input name="password" type="password" autoComplete="current-password" required disabled={pending} suppressHydrationWarning />
          </label>
          {error && <p role="alert" className="text-sm text-destructive">{error}</p>}
          <Button type="submit" size="lg" className="w-full" disabled={pending}>
            {pending ? "Signing in…" : "Sign in"}
          </Button>
          {addingAccount && <Link href="/" className="block text-center text-sm text-muted-foreground hover:text-foreground">Cancel</Link>}
        </form>
      </Card>
    </main>
  );
}
