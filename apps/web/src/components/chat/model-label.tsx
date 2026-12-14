export function ModelOptionLabel({ name, description }: { name: string; description?: string }) {
  return (
    <span className="min-w-0">
      <span className="block truncate">{name}</span>
      {description && <span className="block text-xs text-muted-foreground">{description}</span>}
    </span>
  );
}

export function ModelTriggerLabel({ name, effort }: { name: string; effort: string | null }) {
  return (
    <>
      <span className="truncate">{name}</span>
      {effort && <span className="shrink-0 text-muted-foreground">· {effort}</span>}
    </>
  );
}
