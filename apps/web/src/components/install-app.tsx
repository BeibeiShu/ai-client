"use client";

import { Dialog } from "@base-ui/react/dialog";
import { Download } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";

export function InstallApp() {
  const [visible, setVisible] = useState(false);

  useEffect(() => {
    const displayMode = window.matchMedia("(display-mode: standalone)");
    const updateVisibility = () => {
      const iosStandalone = "standalone" in navigator && navigator.standalone === true;
      setVisible(!displayMode.matches && !iosStandalone);
    };

    updateVisibility();
    displayMode.addEventListener("change", updateVisibility);
    return () => displayMode.removeEventListener("change", updateVisibility);
  }, []);

  if (!visible) return null;

  return (
    <Dialog.Root>
      <Dialog.Trigger render={<Button variant="outline" size="sm" className="shrink-0 justify-start" />}>
        <Download /> Install App
      </Dialog.Trigger>
      <Dialog.Portal>
        <Dialog.Backdrop className="fixed inset-0 z-50 bg-black/30 backdrop-blur-xs" />
        <Dialog.Popup className="fixed top-1/2 left-1/2 z-50 max-h-[calc(100dvh-env(safe-area-inset-top)-env(safe-area-inset-bottom)-2rem)] w-[calc(100%-2rem)] max-w-sm -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-xl border bg-popover p-5 text-popover-foreground shadow-xl">
          <Dialog.Title className="text-base font-semibold">Install App</Dialog.Title>
          <Dialog.Description className="mt-1 text-sm text-muted-foreground">
            Add AI Client to your home screen from your browser.
          </Dialog.Description>
          <div className="mt-4 space-y-4 text-sm">
            <section>
              <h3 className="font-medium">iOS Safari</h3>
              <ol className="mt-1 list-decimal space-y-1 pl-5">
                <li>Tap the Share icon in the bottom or top toolbar.</li>
                <li>Choose <strong>Add to Home Screen</strong>.</li>
              </ol>
            </section>
            <section>
              <h3 className="font-medium">Android Chrome</h3>
              <ol className="mt-1 list-decimal space-y-1 pl-5">
                <li>Tap the ⋮ menu in the top-right corner.</li>
                <li>Choose <strong>Add to Home screen</strong> or <strong>Install app</strong>.</li>
              </ol>
            </section>
          </div>
          <Dialog.Close render={<Button variant="outline" size="sm" className="mt-5" />}>Done</Dialog.Close>
        </Dialog.Popup>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
