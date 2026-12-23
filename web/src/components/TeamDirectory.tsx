import { type ReactNode, useCallback, useEffect, useState } from "react";
import { createPortal } from "react-dom";
import type { AgentInfo, ProjectInfo } from "../../../src/web/protocol.ts";
import { agentLabel, isTeamAgent } from "../agents.ts";
import { api } from "../api.ts";
import { Modal } from "./shell/Dialog.tsx";
import { PageControls, usePage } from "./shell/PagedList.tsx";

type Selection = {
  project: ProjectInfo;
  name: string;
  agent?: AgentInfo;
  error?: string;
};

export function useSelectedAgent(
  project: ProjectInfo | undefined,
  name?: string,
) {
  const [selected, setSelected] = useState<Selection>();
  const first = project?.agents.find((item) => item.name === name);
  const team = isTeamAgent(name);
  const lookup = !!(team && project?.teamNextBefore && !first);
  const current =
    selected && selected.project === project && selected.name === name
      ? selected
      : undefined;
  useEffect(() => {
    if (!project || !name || !lookup || current) return;
    let cancelled = false;
    api.teamAgent(name).then(
      ({ agents }) => {
        if (!cancelled)
          setSelected({
            project,
            name,
            agent: agents.find((a) => a.name === name && a.team),
          });
      },
      (err: Error) => {
        if (!cancelled) setSelected({ project, name, error: err.message });
      },
    );
    return () => {
      cancelled = true;
    };
  }, [project, name, lookup, current]);
  const agent = first ?? (lookup ? current?.agent : undefined);
  const loading = lookup && !current;
  const error = current?.error;
  const unavailable = !!(team && project && !agent && !loading && !error);
  return {
    agent,
    loading,
    unavailable,
    error,
    retry: () => setSelected(undefined),
    choose: (item: AgentInfo) => {
      if (project) setSelected({ project, name: item.name, agent: item });
    },
  };
}

export function TeamDirectory({
  project,
  render,
}: {
  project: ProjectInfo;
  render: (agents: AgentInfo[]) => ReactNode;
}) {
  const load = useCallback(
    async (before: string | undefined, q: string) => {
      if (!before && !q)
        return {
          agents: project.agents.filter((a) => a.team),
          nextBefore: project.teamNextBefore ?? null,
        };
      return api.teamAgents(before, q);
    },
    [project],
  );
  const page = usePage(load);
  return (
    <>
      <PageControls
        page={page}
        label="團隊 Agent 分頁"
        search="搜尋團隊 Agent 名稱"
      />
      {page.data &&
        (page.data.agents.length ? (
          render(page.data.agents)
        ) : (
          <p className="subtle" role="status">
            沒有符合的團隊 Agent。
          </p>
        ))}
    </>
  );
}

export function TeamPicker({
  project,
  onClose,
  onChoose,
}: {
  project: ProjectInfo;
  onClose: () => void;
  onChoose: (item: AgentInfo) => void;
}) {
  return createPortal(
    <Modal className="team-picker" labelledBy="team-title" onClose={onClose}>
      <div className="members-head">
        <h2 className="dialog-title" id="team-title">
          選擇團隊 Agent
        </h2>
        <button
          type="button"
          className="btn btn-outline btn-sm"
          onClick={onClose}
        >
          取消
        </button>
      </div>
      <TeamDirectory
        project={project}
        render={(items) => (
          <ul className="member-list">
            {items.map((item) => (
              <li key={item.name}>
                <button
                  type="button"
                  className="team-choice"
                  onClick={() => onChoose(item)}
                >
                  <strong>{agentLabel(item)}</strong>
                  {item.description && (
                    <span className="subtle">{item.description}</span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        )}
      />
    </Modal>,
    document.body,
  );
}
