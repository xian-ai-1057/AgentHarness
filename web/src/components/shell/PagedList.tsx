import { type ReactNode, useEffect, useState } from "react";

type Cursor = { q: string; pages: string[] };

export function usePage<T extends { nextBefore: string | null }>(
  load: (before: string | undefined, q: string) => Promise<T>,
) {
  const [cursor, setCursor] = useState<Cursor>({ q: "", pages: [] });
  const [result, setResult] = useState<{
    load: typeof load;
    cursor: Cursor;
    data?: T;
    error?: string;
  }>();
  useEffect(() => {
    let cancelled = false;
    const timer = window.setTimeout(
      async () => {
        try {
          const result = await load(cursor.pages.at(-1), cursor.q);
          if (!cancelled) setResult({ load, cursor, data: result });
        } catch (e) {
          if (!cancelled)
            setResult({ load, cursor, error: (e as Error).message });
        }
      },
      cursor.q && !cursor.pages.length ? 200 : 0,
    );
    return () => {
      cancelled = true;
      window.clearTimeout(timer);
    };
  }, [cursor, load]);
  function navigate(next: Cursor) {
    setCursor({ ...next });
  }
  const current =
    result?.load === load && result.cursor === cursor ? result : undefined;
  return {
    data: current?.data,
    error: current?.error,
    cursor,
    navigate,
    reload: () => navigate(cursor),
    reset: () => navigate({ q: "", pages: [] }),
  };
}

export function PageControls({
  page,
  label,
  search,
  action,
  disabled,
  onChange,
}: {
  page: ReturnType<typeof usePage>;
  label: string;
  search?: string;
  action?: ReactNode;
  disabled?: boolean;
  onChange?: () => void;
}) {
  const {
    data,
    error,
    cursor: { pages, q },
  } = page;
  const next = data?.nextBefore;
  function change(cursor: Cursor) {
    onChange?.();
    page.navigate(cursor);
  }
  return (
    <>
      {search && (
        <div className="catalog-actions">
          <input
            type="search"
            className="field catalog-search"
            maxLength={80}
            aria-label={search}
            placeholder={search}
            value={q}
            disabled={disabled}
            onKeyDown={(e) => {
              if (e.key === "Enter") e.preventDefault();
            }}
            onChange={(e) => change({ q: e.target.value, pages: [] })}
          />
          {action}
        </div>
      )}
      {(data || error) && (pages.length > 0 || next) && (
        <nav aria-label={label} className="agent-card-actions catalog-pages">
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={disabled || !pages.length}
            onClick={() => change({ q, pages: pages.slice(0, -1) })}
          >
            上一頁
          </button>
          <span className="member-meta">第 {pages.length + 1} 頁</span>
          <button
            type="button"
            className="btn btn-outline btn-sm"
            disabled={disabled || !next}
            onClick={() => {
              if (next) change({ q, pages: [...pages, next] });
            }}
          >
            下一頁
          </button>
        </nav>
      )}
      {error ? (
        <p role="alert" className="inline-error">
          {error}
        </p>
      ) : (
        !data && <p role="status">讀取中…</p>
      )}
    </>
  );
}
