import {useCallback, useEffect, useMemo, useRef, useState} from 'react';
import {
  ArrowUp,
  Brain,
  Braces,
  Pause,
  Clock3,
  FilePenLine,
  FileText,
  Film,
  Folder,
  FolderPlus,
  Image as ImageIcon,
  Moon,
  PanelLeft,
  PanelRight,
  Plus,
  Save,
  Search,
  Settings,
  ListChecks,
  Terminal,
  Trash2,
  Sun,
  Wrench,
  X,
} from 'lucide-react';
import ReactMarkdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {deleteSession, getAgentConfig, getArtifacts, getSessions, saveAgentConfig, sendMessage, startAgent, stopAgent, subscribeToEvents, uploadWorkspaceFile} from './api';
import {ProjectArtifactsPanel} from './ArtifactViews';
import {AdaptiveEditor, ReferenceAccess, useAdaptive, usePicker} from './Adaptive';
import {ShotActions} from './ShotControls';
import {runShotAction, type CreationMode} from './api';
import {ComposerModels} from './ComposerModels';
import {ComposerSkills} from './ComposerSkills';
import {ResizablePanel} from './ResizablePanel';
import {TurnRail} from './TurnRail';
import {applyAgentEvent, composeAgentPrompt, createChatState, humanize} from './events';
import {matchingSlashCommands, shouldShowSlashCommands, type SlashCommandMatch} from './slashCommands';
import {applyTheme, resolveTheme, THEME_STORAGE_KEY, type Theme} from './theme';
import {initialProject, projectForMode} from './projects';
import type {AgentConfig, Artifact, ChatState, ConfigSection, Message, SessionSummary, WorkspaceUpload} from './types';

const CONTEXT_TARGET = 160_000;
const EMPTY_ARTIFACTS = {artifacts: [] as Artifact[], ratioLocked: false};

type WorkspaceView = 'workspace' | 'settings';

export default function App() {
  const [sessions, setSessions] = useState<SessionSummary[]>([]);
  const [selectedSessionId, setSelectedSessionId] = useState('');
  const [chat, setChat] = useState<ChatState>(() => createChatState());
  const [{artifacts, ratioLocked}, setArtifacts] = useState(EMPTY_ARTIFACTS);
  const [shotAction, setShotAction] = useState<{shot: string; action: string} | null>(null);
  const [workspaceView, setWorkspaceView] = useState<WorkspaceView>('workspace');
  const [mode, setMode] = useState<CreationMode>('adaptive');
  const adaptive = mode === 'adaptive';
  const modeRef = useRef<CreationMode>('adaptive');
  const lastProjects = useRef<Partial<Record<CreationMode, string>>>({});
  const initialized = useRef(false);
  const experimental = mode === 'experimental';
  const [connecting, setConnecting] = useState(false);
  const selectedRef = useRef('');
  const submitting = useRef(false);
  const artifactRequest = useRef(0);
  const [sidebarOpen, setSidebarOpen] = useState(true);
  const [mobileSidebarOpen, setMobileSidebarOpen] = useState(false);
  const [panelPreference, setPanelPreference] = useState<boolean>();
  const panelOpen = panelPreference ?? (artifacts.length > 0 && window.matchMedia('(min-width: 1041px)').matches);
  const [theme, setTheme] = useState<Theme>(() => resolveTheme(document.documentElement.dataset.theme, false));
  const [draft, setDraft] = useState('');
  const [draftRatio, setDraftRatio] = useState<string>();
  const storedRatio = sessions.find((s) => s.sessionId === selectedSessionId)?.aspectRatio || '16:9';
  const [workspaceUploads, setWorkspaceUploads] = useState<WorkspaceUpload[]>([]);
  const drafts = useRef(new Map<string, {text: string; ratio?: string; files: WorkspaceUpload[]}>());
  const [uploadingFiles, setUploadingFiles] = useState(false);
  const [loadError, setLoadError] = useState('');
  const [newProjectOpen, setNewProjectOpen] = useState(false);
  const [newProjectName, setNewProjectName] = useState('');
  const [newProjectError, setNewProjectError] = useState('');
  const [creatingProject, setCreatingProject] = useState(false);
  const [pendingDelete, setPendingDelete] = useState<SessionSummary>();
  const [deleting, setDeleting] = useState(false);
  const scrollRef = useRef<HTMLDivElement>(null);
  const composerRef = useRef<HTMLDivElement>(null);
  const followLatest = useRef(true);
  const textareaRef = useRef<HTMLTextAreaElement>(null);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const filesAwaitingProject = useRef<File[]>([]);

  const slashMatches = useMemo(() => matchingSlashCommands(draft), [draft]);
  const showSlashCommands = !experimental && shouldShowSlashCommands(draft, chat.busy);

  useEffect(() => {
    const key = mode + ':' + selectedSessionId;
    if (draft || draftRatio || workspaceUploads.length) {
      drafts.current.set(key, {text: draft, ratio: draftRatio, files: workspaceUploads});
    } else drafts.current.delete(key);
  }, [mode, selectedSessionId, draft, draftRatio, workspaceUploads]);

  useEffect(() => {
    applyTheme(theme);
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, theme);
    } catch {
      // Theme still applies when persistence is unavailable.
    }
  }, [theme]);

  const refreshSessions = useCallback(async () => {
    const state = await getSessions();
    setSessions(state.sessions);
    return state;
  }, []);

  const refreshArtifacts = useCallback(async (sessionId: string) => {
    if (!sessionId || selectedRef.current !== sessionId) return;
    const request = ++artifactRequest.current;
    try {
      const payload = await getArtifacts(sessionId);
      if (request === artifactRequest.current && selectedRef.current === sessionId) setArtifacts(payload);
    } catch (error) {
      if (request === artifactRequest.current && selectedRef.current === sessionId) setLoadError(String(error));
    }
  }, []);

  const editor = useAdaptive(selectedSessionId, adaptive, artifacts, chat.busy, refreshArtifacts, setLoadError, text => {
    setDraft(text);
    setPanelPreference(window.matchMedia('(min-width: 1041px)').matches);
    textareaRef.current?.focus();
  });
  const picker = usePicker(editor, adaptive && !chat.busy && !showSlashCommands, draft, setDraft, textareaRef);

  const selectProject = useCallback((id: string, next: CreationMode) => {
    if (initialized.current && selectedRef.current === id && modeRef.current === next) return;
    const fromBlank = initialized.current && !selectedRef.current && modeRef.current === next && id;
    initialized.current = true;
    modeRef.current = next;
    lastProjects.current[next] = id;
    selectedRef.current = id;
    followLatest.current = true;
    ++artifactRequest.current;
    try {
      sessionStorage.setItem('vimax.activeMode', next);
      sessionStorage.setItem('vimax.project.' + next, id);
    } catch { /* storage unavailable */ }
    setMode(next);
    setSelectedSessionId(id);
    const saved = drafts.current.get(next + ':' + (fromBlank ? '' : id));
    if (fromBlank) drafts.current.delete(next + ':');
    setDraft(saved?.text ?? '');
    setDraftRatio(saved?.ratio);
    setWorkspaceUploads(saved?.files ?? []);
    if (fileInputRef.current) fileInputRef.current.value = '';
    setArtifacts(EMPTY_ARTIFACTS);
    setShotAction(null);
    setChat(createChatState());
    setLoadError('');
  }, []);

  function chooseMode(next: CreationMode) {
    let preferred = lastProjects.current[next];
    try { preferred ??= sessionStorage.getItem('vimax.project.' + next) ?? ''; } catch { /* use in-memory selection */ }
    selectProject(projectForMode(sessions, next, preferred), next);
  }

  const updateProjects = useCallback((list: SessionSummary[], deletedId?: string) => {
    setSessions(list);
    if (!deletedId) return;
    const current = modeRef.current;
    drafts.current.delete(current + ':' + deletedId);
    if (deletedId === selectedRef.current) selectProject(projectForMode(list, current), current);
  }, [selectProject]);

  useEffect(() => {
    if (!ratioLocked || !draftRatio || chat.busy) return;
    // Media may arrive after a draft choice, or a stopped turn may have saved it without a session event.
    setDraftRatio(undefined);
    if (draftRatio !== storedRatio) void refreshSessions().catch((error) => setLoadError(String(error)));
  }, [ratioLocked, draftRatio, storedRatio, chat.busy, refreshSessions]);

  useEffect(() => {
    let cancelled = false;
    void refreshSessions().then((state) => {
      if (cancelled || initialized.current) return;
      const initial = initialProject(state.sessions, state.activeSessionId);
      selectProject(initial.id, initial.mode);
    }).catch((error) => { if (!cancelled) setLoadError(String(error)); });
    return () => { cancelled = true; };
  }, [refreshSessions, selectProject]);

  useEffect(() => {
    if (!selectedSessionId) return;
    return subscribeToEvents(selectedSessionId, (event) => {
      if (selectedRef.current !== selectedSessionId) return;
      if (event.type === 'shot_action' || event.type === 'workspace_snapshot') {
        if (event.live?.mode && event.live.mode !== mode) return;
        setShotAction(event.shotAction ?? null);
        if (!event.shotAction) void refreshArtifacts(selectedSessionId);
        if (event.type === 'shot_action') return;
      }
      if (event.type === 'sessions_changed') {
        updateProjects(event.sessions || [], event.deletedSessionId);
        return;
      }
      if (event.type === 'session' && event.session?.active_session_id && event.session.active_session_id !== selectedSessionId) {
        const id = event.session.active_session_id;
        void refreshSessions().then(({sessions}) => {
          if (selectedRef.current === selectedSessionId && modeRef.current === mode &&
              sessions.some(s => s.sessionId === id && s.creationMode === mode)) selectProject(id, mode);
        }).catch(error => { if (selectedRef.current === selectedSessionId) setLoadError(String(error)); });
        return;
      }
      if (event.type === 'session' || event.type === 'done') void refreshArtifacts(selectedSessionId);
      setChat((state) => applyAgentEvent(state, event));
    }, () => undefined);
  }, [refreshArtifacts, refreshSessions, selectProject, selectedSessionId, mode, updateProjects]);

  useEffect(() => {
    if (!selectedSessionId) return;
    void refreshArtifacts(selectedSessionId);
    if (!chat.busy) return;
    const timer = window.setInterval(() => void refreshArtifacts(selectedSessionId), 2_000);
    return () => window.clearInterval(timer);
  }, [refreshArtifacts, chat.busy, selectedSessionId, workspaceView]);

  const hasConversation = chat.messages.length > 0 || chat.busy;
  useEffect(() => {
    const box = scrollRef.current;
    const composer = composerRef.current;
    if (!box || !composer || !hasConversation) return;
    const fit = () => {
      box.parentElement?.style.setProperty('--composer-clearance', composer.offsetHeight + 'px');
      if (followLatest.current) box.scrollTop = box.scrollHeight;
    };
    const observer = new ResizeObserver(fit);
    observer.observe(composer);
    fit();
    return () => observer.disconnect();
  }, [hasConversation, workspaceView]);

  useEffect(() => {
    const element = scrollRef.current;
    if (element && followLatest.current) element.scrollTop = element.scrollHeight;
  }, [chat.messages, workspaceView]);

  useEffect(() => {
    const textarea = textareaRef.current;
    if (!textarea) return;
    textarea.style.height = '0px';
    textarea.style.height = `${Math.min(168, Math.max(28, textarea.scrollHeight))}px`;
  }, [draft]);

  function openSession(sessionId: string) {
    selectProject(sessionId, mode);
    setWorkspaceView('workspace');
    setMobileSidebarOpen(false);
  }

  function openNewProjectDialog() {
    setNewProjectName('');
    setNewProjectError('');
    setNewProjectOpen(true);
  }

  async function newProject() {
    const projectName = newProjectName.trim();
    if (!projectName || creatingProject) return;
    setCreatingProject(true);
    setNewProjectError('');
    setLoadError('');
    setMobileSidebarOpen(false);
    try {
      const {sessionId} = await startAgent({newSession: true, projectName, mode});
      selectProject(sessionId, mode);
      await refreshSessions();
      setWorkspaceView('workspace');
      setNewProjectOpen(false);
      setNewProjectName('');
      const files = filesAwaitingProject.current;
      filesAwaitingProject.current = [];
      if (files.length) await uploadFiles(files, sessionId);
      textareaRef.current?.focus();
    } catch (error) {
      setNewProjectError(error instanceof Error ? error.message : String(error));
    } finally {
      setCreatingProject(false);
    }
  }

  async function submit() {
    const text = draft.trim();
    if (!text || (chat.busy && !chat.turnId) || uploadingFiles || submitting.current || editor.saving) return;
    if (adaptive && editor.missing) return;
    submitting.current = true;
    followLatest.current = true;
    setConnecting(true);
    const before = selectedRef.current;
    let target = before;
    setLoadError('');
    try {
      const {sessionId} = chat.busy ? {sessionId: before} : await startAgent(before ? {sessionId: before, mode} : {newSession: true, mode});
      if (selectedRef.current !== before) return;
      target = sessionId;
      if (!before) {
        selectProject(sessionId, mode);
        await refreshSessions();
      }
      const outbound = composeAgentPrompt(text, workspaceUploads.map((file) => file.path));
      await sendMessage(sessionId, outbound, text, chat.busy ? chat.turnId : undefined, chat.busy || ratioLocked ? undefined : draftRatio,
        mode, adaptive && !chat.busy ? editor.policy : undefined);
      if (!before && selectedRef.current === target) setDraftRatio(draftRatio);
      if (selectedRef.current === target) {
        setDraft((current) => current.trim() === text ? '' : current);
        editor.reset();
        setWorkspaceUploads([]);
      }
    } catch (error) {
      if (selectedRef.current === target) setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      submitting.current = false;
      setConnecting(false);
    }
  }

  async function uploadFiles(files: File[], sessionId = selectedSessionId) {
    if (!files?.length) return;
    if (!sessionId) {
      filesAwaitingProject.current = files;
      openNewProjectDialog();
      return;
    }
    setUploadingFiles(true);
    setLoadError('');
    let uploadedAny = false;
    try {
      for (const file of Array.from(files)) {
        const result = await uploadWorkspaceFile(sessionId, file);
        uploadedAny = true;
        if (selectedRef.current !== sessionId) break;
        setWorkspaceUploads((current) => [
          ...current.filter((item) => item.path !== result.file.path),
          result.file,
        ]);
      }
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = '';
      if (uploadedAny) await refreshArtifacts(sessionId);
      setUploadingFiles(false);
      textareaRef.current?.focus();
    }
  }

  async function stop() {
    try { await stopAgent(selectedSessionId, chat.turnId); }
    catch (error) { setLoadError(String(error)); }
  }

  async function confirmDelete() {
    if (!pendingDelete || deleting) return;
    const sessionId = pendingDelete.sessionId;
    setDeleting(true);
    setLoadError('');
    try {
      const state = await deleteSession(sessionId);
      updateProjects(state.sessions, sessionId);
      setPendingDelete(undefined);
    } catch (error) {
      setLoadError(error instanceof Error ? error.message : String(error));
    } finally {
      setDeleting(false);
    }
  }

  const contextPercent = Math.min(100, Math.round((chat.promptTokens / CONTEXT_TARGET) * 100));
  const openNavigation = (
    <>
      <SidebarToggle mobile onClick={() => setMobileSidebarOpen(true)} />
      {!sidebarOpen && <SidebarToggle onClick={() => setSidebarOpen(true)} />}
    </>
  );

  return (
    <div className="app-shell">
      <Sidebar
        open={sidebarOpen}
        mobileOpen={mobileSidebarOpen}
        sessions={sessions.filter(s => s.creationMode === mode)}
        selectedSessionId={selectedSessionId}
        activeView={workspaceView}
        onToggle={() => setSidebarOpen((value) => !value)}
        onMobileClose={() => setMobileSidebarOpen(false)}
        onNew={openNewProjectDialog}
        onSelect={(sessionId) => void openSession(sessionId)}
        onWorkspace={() => {
          setWorkspaceView('workspace');
          setMobileSidebarOpen(false);
        }}
        onSettings={() => {
          setWorkspaceView('settings');
          setMobileSidebarOpen(false);
        }}
        onDelete={setPendingDelete}
      />

      <main className={`workspace-main${workspaceView === 'workspace' && !hasConversation ? ' is-welcome' : ''}`}>
        {workspaceView === 'workspace' && <div aria-hidden="true" data-mode={mode} className={'chat-dot-field' + (hasConversation ? ' is-reading' : '')}/>}
        {workspaceView === 'workspace' ? (
          <div className="workspace-utility-bar">
            {openNavigation}
            <div className="creation-mode" role="radiogroup" aria-label="Creation mode">
              {(['adaptive', 'chat', 'experimental'] as const).map((value, i) => <label key={value}>
                <input type="radio" name="creation-mode" value={value} checked={mode === value}
                  disabled={chat.busy || connecting || uploadingFiles || creatingProject || !!shotAction || editor.saving}
                  onChange={() => chooseMode(value)}/>
                {['Adaptive Mode', 'Workflow Mode', 'Code to Video'][i]}
              </label>)}
            </div>
            <div className="workspace-utility-actions">
              <ThemeToggle theme={theme} onToggle={() => setTheme((current) => current === 'dark' ? 'light' : 'dark')} />
              <button className="library-toggle" onClick={() => setPanelPreference(!panelOpen)} aria-label="Artifacts" title="Artifacts" aria-expanded={panelOpen} aria-controls="storyboard-panel">
                <PanelRight size={16} /><span>Artifacts</span>
              </button>
            </div>
          </div>
        ) : (
          <header className="workspace-header">
            <div className="workspace-title-row">
              {openNavigation}
              <div className="workspace-title-copy">
                <strong>Settings</strong>
                <span>configs/agent.local.yaml</span>
              </div>
            </div>
            <ThemeToggle theme={theme} onToggle={() => setTheme((current) => current === 'dark' ? 'light' : 'dark')} />
          </header>
        )}

        {workspaceView === 'workspace' ? (
          <div className="conversation-frame">
            <div className="conversation" ref={scrollRef} onScroll={event => {
              const box = event.currentTarget;
              followLatest.current = box.scrollHeight - box.scrollTop - box.clientHeight < 24;
            }}>
              {!hasConversation ? (
                <EmptyState experimental={experimental}/>
              ) : (
                <div className="message-stream">
                  {chat.messages.map((message) => <MessageRow key={message.id} message={message} />)}
                  {chat.busy && <ThinkingRow messages={chat.messages} />}
                </div>
              )}
            </div>
            {hasConversation && <TurnRail key={selectedSessionId} scroll={scrollRef} messages={chat.messages}/>}
          </div>
        ) : (
          <SettingsView />
        )}

        {workspaceView === 'workspace' && <div className="composer-zone" ref={composerRef}>
          {loadError && (
            <div className="inline-error" role="alert">
              <span>{loadError}</span>
              <button onClick={() => setLoadError('')} aria-label="Dismiss error"><X size={15} /></button>
            </div>
          )}
          {showSlashCommands && <SlashCommandMenu matches={slashMatches} contextPercent={contextPercent} onSelect={(command) => {
            setDraft(command);
            textareaRef.current?.focus();
          }} />}
          {picker.menu}
          <div className={`composer ${chat.busy ? 'is-busy' : ''}`}>
            <textarea
              ref={textareaRef}
              value={draft}
              onChange={(event) => { setDraft(event.target.value); picker.caret(event.target.selectionStart); }}
              onClick={event => picker.caret(event.currentTarget.selectionStart)}
              onCompositionStart={() => picker.compose(true)}
              onCompositionEnd={() => picker.compose(false)}
              onBlur={() => picker.caret(-1)}
              onKeyDown={(event) => {
                if (event.nativeEvent.isComposing || event.nativeEvent.keyCode === 229) return;
                if (picker.key(event)) return;
                if (showSlashCommands && event.key === 'Tab' && slashMatches[0]) {
                  event.preventDefault();
                  setDraft(slashMatches[0].name);
                  return;
                }
                if (event.key === 'Enter' && !event.shiftKey) {
                  event.preventDefault();
                  void submit();
                }
              }}
              placeholder={chat.busy ? 'Guide this turn…' : adaptive ? 'Describe your video or @ a reference…' : experimental ? 'Describe a scene to animate…' : 'Turn an idea, script, or novel into a video…'}
              aria-label="Message ViMax"
              rows={1}
            />
            {adaptive && picker.tags}
            {(workspaceUploads.some(file => !adaptive || !editor.policy.mentions.some(a => a.path === file.path)) || uploadingFiles) && (
              <div className="composer-attachments" aria-live="polite">
                {workspaceUploads.filter(file => !adaptive || !editor.policy.mentions.some(a => a.path === file.path)).map((file) => (
                  <span className="composer-attachment" key={file.path} title={file.path}>
                    <FileText size={13} />
                    <span>{file.name}</span>
                    <button
                      type="button"
                      onClick={() => setWorkspaceUploads((current) => current.filter((item) => item.path !== file.path))}
                      aria-label={`Remove ${file.name} from this message`}
                    >
                      <X size={12} />
                    </button>
                  </span>
                ))}
                {uploadingFiles && <span className="composer-uploading">Uploading…</span>}
              </div>
            )}
            <div className="composer-controls">
              <input
                ref={fileInputRef}
                className="composer-file-input"
                type="file"
                multiple
                onChange={(event) => {
                  const files = Array.from(event.currentTarget.files || []);
                  event.currentTarget.value = '';
                  void uploadFiles(files);
                }}
                tabIndex={-1}
              />
              <button
                type="button"
                className="composer-add"
                onClick={() => fileInputRef.current?.click()}
                disabled={uploadingFiles}
                aria-label="Upload files to workspace"
                aria-busy={uploadingFiles}
                title="Upload files to workspace"
              >
                <Plus size={20} />
              </button>
              <ComposerModels experimental={experimental} key={mode} busy={chat.busy} ratio={draftRatio ?? storedRatio} ratioLocked={ratioLocked}
                onModelsChanged={() => { if (adaptive) void refreshArtifacts(selectedSessionId); }}
                onRatio={setDraftRatio} onNewProject={openNewProjectDialog} />
              {mode === 'chat' && <ComposerSkills busy={chat.busy}/>}
              {adaptive && !chat.busy && <ReferenceAccess editor={editor} key={selectedSessionId}/>}
              <div className="composer-spacer" />
              {chat.busy && (
                <button className="send-button stop" onClick={() => void stop()} aria-label="Stop generation" title="Stop generation"><Pause size={17} /></button>
              )}
              {(!chat.busy || draft.trim()) && (
                <button className="send-button" onClick={() => void submit()} disabled={!draft.trim() || uploadingFiles || (chat.busy && !chat.turnId)} aria-label={chat.busy ? 'Steer current turn' : 'Send message'} title={chat.busy ? 'Steer current turn' : 'Send message'}><ArrowUp size={19} /></button>
              )}
            </div>
          </div>
        </div>}
      </main>

      <AdaptiveEditor.Provider value={adaptive ? editor : undefined}>
      <ShotActions.Provider value={{experimental: mode !== 'chat', busy: chat.busy || !!shotAction, run: async (shot, action, details) => {
        await runShotAction(selectedSessionId, shot, action, details);
        await refreshArtifacts(selectedSessionId);
      }}}><ProjectArtifactsPanel
        key={selectedSessionId + ':' + mode}
        experimental={mode !== 'chat'}
        adaptive={adaptive}
        open={panelOpen && workspaceView === 'workspace'}
        artifacts={artifacts}
        generating={shotAction && shotAction.action !== 'edit' ? [...chat.generating, shotAction.shot + (shotAction.action === 'image' ? '/first_frame.png' : '/video.mp4')] : chat.generating}
        onClose={() => setPanelPreference(false)}
      /></ShotActions.Provider>
      </AdaptiveEditor.Provider>
      <DeleteProjectDialog
        session={pendingDelete}
        deleting={deleting}
        onCancel={() => !deleting && setPendingDelete(undefined)}
        onConfirm={() => void confirmDelete()}
      />
      <NewProjectDialog
        open={newProjectOpen}
        name={newProjectName}
        error={newProjectError}
        creating={creatingProject}
        onNameChange={(value) => {
          setNewProjectName(value);
          setNewProjectError('');
        }}
        onCancel={() => {
          if (creatingProject) return;
          filesAwaitingProject.current = [];
          setNewProjectOpen(false);
          setNewProjectError('');
        }}
        onConfirm={() => void newProject()}
      />
    </div>
  );
}

function SidebarToggle({expanded = false, mobile = false, onClick}: {
  expanded?: boolean;
  mobile?: boolean;
  onClick: () => void;
}) {
  const label = !expanded ? 'Open navigation' : mobile ? 'Close navigation' : 'Collapse navigation';
  return (
    <button type="button" className={`sidebar-toggle ${mobile ? 'mobile-only' : 'desktop-only'}`}
      aria-label={label} title={label} aria-expanded={expanded} aria-controls="navigation-panel" onClick={onClick}>
      <PanelLeft size={16} strokeWidth={1.55} />
    </button>
  );
}

function Sidebar({open, mobileOpen, sessions, selectedSessionId, activeView, onToggle, onMobileClose, onNew, onSelect, onWorkspace, onSettings, onDelete}: {
  open: boolean;
  mobileOpen: boolean;
  sessions: SessionSummary[];
  selectedSessionId: string;
  activeView: WorkspaceView;
  onToggle: () => void;
  onMobileClose: () => void;
  onNew: () => void;
  onSelect: (sessionId: string) => void;
  onWorkspace: () => void;
  onSettings: () => void;
  onDelete: (session: SessionSummary) => void;
}) {
  return (
    <>
      {mobileOpen && <button className="sidebar-scrim" onClick={onMobileClose} aria-label="Close navigation" />}
      <ResizablePanel side="navigation" className={`sidebar ${open ? 'is-open' : 'is-collapsed'} ${mobileOpen ? 'is-mobile-open' : ''}`}>
        <div className="sidebar-brand">
          <strong>ViMax</strong>
          <SidebarToggle expanded onClick={onToggle} />
          <SidebarToggle expanded mobile onClick={onMobileClose} />
        </div>
        <nav className="primary-nav" aria-label="Primary navigation">
          <button onClick={onNew}><FolderPlus size={17} /><span>New project</span></button>
          <button className={activeView === 'workspace' ? 'is-active' : ''} onClick={onWorkspace}><Folder size={17} /><span>Workspace</span></button>
          <button className={activeView === 'settings' ? 'is-active' : ''} onClick={onSettings}><Settings size={17} /><span>Settings</span></button>
        </nav>
        <div className="session-section">
          <div className="section-label"><span>Projects</span></div>
          <div className="session-list">
            {sessions.map((session) => (
              <div
                key={session.sessionId}
                className={`session-item ${session.sessionId === selectedSessionId ? 'is-selected' : ''}`}
              >
                <button className="session-open" onClick={() => onSelect(session.sessionId)}
                  aria-current={session.sessionId === selectedSessionId ? 'page' : undefined}
                  title={`${sessionTitle(session)} · ${relativeTime(session.updatedAt)} · ${stageLabel(session.stage)}`}>
                  <strong>{sessionTitle(session)}</strong>
                </button>
                <button className="session-delete" onClick={() => onDelete(session)} aria-label={`Delete ${sessionTitle(session)}`} title="Delete project">
                  <Trash2 size={14} />
                </button>
              </div>
            ))}
            {sessions.length === 0 && <span className="empty-list">No projects yet</span>}
          </div>
        </div>
      </ResizablePanel>
    </>
  );
}

function EmptyState({experimental}: {experimental: boolean}) {
  return (
    <section className="empty-state">
      <img className="empty-state-logo" src="/vimax.svg" alt="ViMax" draggable={false} />
      <h1>{experimental ? 'What should we animate?' : 'What should we create?'}</h1>
    </section>
  );
}

function ThemeToggle({theme, onToggle}: {theme: Theme; onToggle: () => void}) {
  const dark = theme === 'dark';
  return (
    <button
      type="button"
      className="icon-button theme-toggle"
      onClick={onToggle}
      aria-label={dark ? 'Use light mode' : 'Use dark mode'}
      aria-pressed={dark}
      title={dark ? 'Light mode' : 'Dark mode'}
    >
      {dark ? <Sun size={18} /> : <Moon size={18} />}
    </button>
  );
}

function MessageRow({message}: {message: Message}) {
  if (message.role === 'activity') return <ActivityRow message={message} />;
  return (
    <article className={`message-row role-${message.role}`}>
      <div className="message-body">
        <ReactMarkdown remarkPlugins={[remarkGfm]} components={{a: (props) => <a {...props} target="_blank" rel="noreferrer" />}}>
          {message.text}
        </ReactMarkdown>
      </div>
    </article>
  );
}

function ActivityRow({message}: {message: Message}) {
  const stage = message.stage ? humanize(message.stage) : '';
  const detail = stage.toLowerCase() === message.text.toLowerCase() ? message.text : [stage, message.text].filter(Boolean).join(' · ');
  const toolKind = activityToolKind(message.tool);
  return (
    <div className={`activity-row status-${message.status || 'done'}`}>
      <span className={`activity-indicator tool-${toolKind}`}><ActivityToolIcon tool={message.tool} /></span>
      <div>
        <strong>{humanize(message.tool || 'Workflow')}</strong>
        <span>{detail}</span>
      </div>
    </div>
  );
}

function ActivityToolIcon({tool}: {tool?: string}) {
  const name = (tool || '').toLowerCase();
  const props = {size: 13, strokeWidth: 1.8};
  const kind = activityToolKind(name);
  if (kind === 'planning') return <FilePenLine {...props} />;
  if (kind === 'render') return <Film {...props} />;
  if (kind === 'image') return <ImageIcon {...props} />;
  if (name === 'read_json' || name === 'write_json') return <Braces {...props} />;
  if (name === 'read_file' || name === 'write_file') return <FileText {...props} />;
  if (name === 'list_files' || name === 'glob_files') return <Folder {...props} />;
  if (name === 'search_text') return <Search {...props} />;
  if (name.startsWith('memory_')) return <Brain {...props} />;
  if (name.startsWith('todo_')) return <ListChecks {...props} />;
  if (name === 'run_shell' || name === 'bash') return <Terminal {...props} />;
  if (name === 'sleep') return <Clock3 {...props} />;
  return <Wrench {...props} />;
}

function activityToolKind(tool?: string) {
  const name = (tool || '').toLowerCase();
  if (name.includes('narrative_planning') || name.includes('novel_planning') ||
      ['plan_novel', 'plan_narrative', 'construct_camera_tree', 'generate_script', 'design_characters', 'generate_storyboard'].includes(name)) return 'planning';
  if (name.includes('render_video') || name === 'detect_shot_boundaries') return 'render';
  if (name.includes('image') || ['generate_keyframe_candidates', 'generate_character_views', 'derive_camera_view'].includes(name)) return 'image';
  if (name.startsWith('memory_')) return 'memory';
  if (name.startsWith('todo_')) return 'todo';
  if (name === 'run_shell' || name === 'bash') return 'shell';
  if (name === 'sleep') return 'time';
  return 'file';
}

function ThinkingRow({messages}: {messages: Message[]}) {
  const running = [...messages].reverse().find((message) => message.role === 'activity' && message.status === 'running');
  return (
    <div className="thinking-row">
      <span className="thinking-mark"><i /><i /><i /></span>
      <span>{running ? `${humanize(running.tool || 'ViMax')} · ${running.text}` : 'ViMax is thinking'}</span>
    </div>
  );
}

function SlashCommandMenu({matches, contextPercent, onSelect}: {matches: SlashCommandMatch[]; contextPercent: number; onSelect: (command: string) => void}) {
  return (
    <div className="slash-command-menu" role="listbox" aria-label="Slash commands">
      {matches.length > 0 ? matches.map((command) => (
        <button key={command.name} role="option" aria-selected="false" onMouseDown={(event) => event.preventDefault()} onClick={() => onSelect(command.name)}>
          <code><span><b>{command.matchedPrefix}</b><span>{command.unmatchedSuffix}</span></span>{command.name === '/compact' && <em>{contextPercent}%</em>}</code>
          <small>{command.description}</small>
        </button>
      )) : <span className="slash-command-empty">No matching commands</span>}
    </div>
  );
}

const CONFIG_SECTIONS: Array<{key: keyof AgentConfig['sections']; title: string; description: string}> = [
  {key: 'llm', title: 'Agent LLM', description: 'Planning, tool selection, and conversation'},
  {key: 'image', title: 'Image generation', description: 'Characters, keyframes, and shot frames'},
  {key: 'video', title: 'Video generation', description: 'Shot clips and final video'},
  {key: 'embedding', title: 'Embedding', description: 'Optional novel retrieval'},
  {key: 'reranker', title: 'Reranker', description: 'Optional novel retrieval ranking'},
];

function SettingsView() {
  const [config, setConfig] = useState<AgentConfig>();
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [status, setStatus] = useState('');

  useEffect(() => {
    let cancelled = false;
    void getAgentConfig()
      .then((payload) => !cancelled && setConfig(payload))
      .catch((error) => !cancelled && setStatus(error instanceof Error ? error.message : String(error)))
      .finally(() => !cancelled && setLoading(false));
    return () => { cancelled = true; };
  }, []);

  function update(section: keyof AgentConfig['sections'], field: keyof ConfigSection, value: string) {
    setStatus('');
    setConfig((current) => current ? {
      ...current,
      sections: {
        ...current.sections,
        [section]: {...current.sections[section], [field]: value},
      },
    } : current);
  }

  async function save() {
    if (!config || saving) return;
    setSaving(true);
    setStatus('');
    try {
      setConfig(await saveAgentConfig(config));
      setStatus('Saved');
    } catch (error) {
      setStatus(error instanceof Error ? error.message : String(error));
    } finally {
      setSaving(false);
    }
  }

  if (loading) return <div className="settings-loading">Loading configuration…</div>;
  if (!config) return <div className="settings-loading is-error">{status || 'Configuration unavailable'}</div>;
  return (
    <section className="settings-view">
      <header>
        <div><span>Local configuration</span><h1>Settings</h1></div>
        <div className="settings-save-group">
          {status && <span className={status === 'Saved' ? 'is-saved' : 'is-error'}>{status}</span>}
          <button className="settings-save" onClick={() => void save()} disabled={saving}>
            <Save size={15} />{saving ? 'Saving…' : 'Save'}
          </button>
        </div>
      </header>
      <div className="settings-sections">
        {CONFIG_SECTIONS.map((definition) => (
          <ConfigSectionEditor
            key={definition.key}
            definition={definition}
            value={config.sections[definition.key]}
            onChange={(field, value) => update(definition.key, field, value)}
          />
        ))}
      </div>
    </section>
  );
}

function ConfigSectionEditor({definition, value, onChange}: {
  definition: {title: string; description: string};
  value: ConfigSection;
  onChange: (field: keyof ConfigSection, value: string) => void;
}) {
  return (
    <section className="config-section">
      <header><h2>{definition.title}</h2><p>{definition.description}</p></header>
      <div className="config-fields">
        {value.model_provider !== undefined && (
          <label><span>Model provider</span><input value={value.model_provider} onChange={(event) => onChange('model_provider', event.target.value)} /></label>
        )}
        <label><span>Model</span><input value={value.model} onChange={(event) => onChange('model', event.target.value)} /></label>
        <label className="config-field-wide"><span>Base URL</span><input value={value.base_url} onChange={(event) => onChange('base_url', event.target.value)} inputMode="url" /></label>
        <label className="config-field-wide">
          <span>API key <i className={value.has_api_key ? 'is-configured' : ''}>{value.has_api_key ? 'Configured' : 'Not configured'}</i></span>
          <input type="password" value={value.api_key} onChange={(event) => onChange('api_key', event.target.value)} placeholder={value.has_api_key ? 'Leave blank to keep current key' : 'Enter API key'} autoComplete="off" />
        </label>
      </div>
    </section>
  );
}

function DeleteProjectDialog({session, deleting, onCancel, onConfirm}: {
  session?: SessionSummary;
  deleting: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  useEffect(() => {
    if (!session) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !deleting) onCancel();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [deleting, onCancel, session]);

  if (!session) return null;
  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onCancel()}>
      <section className="delete-dialog" role="dialog" aria-modal="true" aria-labelledby="delete-project-title">
        <span className="dialog-icon"><Trash2 size={18} /></span>
        <div className="dialog-copy">
          <h2 id="delete-project-title">Delete project?</h2>
          <p><strong>{sessionTitle(session)}</strong> and its generated files will be permanently removed.</p>
        </div>
        <div className="dialog-actions">
          <button onClick={onCancel} disabled={deleting} autoFocus>Cancel</button>
          <button className="danger" onClick={onConfirm} disabled={deleting}>{deleting ? 'Deleting…' : 'Delete'}</button>
        </div>
      </section>
    </div>
  );
}

function NewProjectDialog({open, name, error, creating, onNameChange, onCancel, onConfirm}: {
  open: boolean;
  name: string;
  error: string;
  creating: boolean;
  onNameChange: (value: string) => void;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  useEffect(() => {
    if (!open) return;
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape' && !creating) onCancel();
    };
    window.addEventListener('keydown', onKeyDown);
    return () => window.removeEventListener('keydown', onKeyDown);
  }, [creating, onCancel, open]);

  if (!open) return null;
  return (
    <div className="dialog-backdrop" role="presentation" onMouseDown={(event) => event.target === event.currentTarget && onCancel()}>
      <form className="project-dialog" role="dialog" aria-modal="true" aria-labelledby="new-project-title" onSubmit={(event) => {
        event.preventDefault();
        onConfirm();
      }}>
        <span className="dialog-icon is-create"><FolderPlus size={18} /></span>
        <div className="dialog-copy">
          <h2 id="new-project-title">Create a new project</h2>
          <p>Name the workspace before creating it.</p>
        </div>
        <label className="project-name-field">
          <span>Project name</span>
          <input
            value={name}
            onChange={(event) => onNameChange(event.target.value)}
            placeholder="Untitled video"
            maxLength={64}
            autoFocus
            disabled={creating}
          />
          {error && <small role="alert">{error}</small>}
        </label>
        <div className="dialog-actions">
          <button type="button" onClick={onCancel} disabled={creating}>Cancel</button>
          <button type="submit" className="primary" disabled={creating || !name.trim()}>{creating ? 'Creating…' : 'Create'}</button>
        </div>
      </form>
    </div>
  );
}

function sessionTitle(session?: SessionSummary) {
  if (!session) return 'New video';
  if (session.projectName) return session.projectName;
  const source = session.idea || (session.summary === 'Experimental' ? 'Code to Video' : session.summary);
  if (source) return source.length > 38 ? `${source.slice(0, 38).trim()}…` : source;
  return session.sessionId.replace(/^\d{8}-\d{6}-?/, '') || 'Untitled video';
}

function stageLabel(stage: string) {
  const labels: Record<string, string> = {
    created: 'Created',
    narrative_planning: 'Planning',
    narrative_planned: 'Plan ready',
    novel_planning: 'Planning novel',
    novel_planned: 'Novel ready',
    rendering: 'Rendering',
    rendered: 'Rendered',
    error: 'Needs attention',
  };
  return labels[stage] || humanize(stage || 'Created');
}

function relativeTime(value: string) {
  const timestamp = Date.parse(value);
  if (!Number.isFinite(timestamp)) return 'Recently';
  const delta = Math.max(0, Date.now() - timestamp);
  const minutes = Math.floor(delta / 60_000);
  if (minutes < 1) return 'Now';
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  if (hours < 24) return `${hours}h`;
  return `${Math.floor(hours / 24)}d`;
}
