"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Activity,
  AlertTriangle,
  ArrowLeftRight,
  ArrowUpRight,
  BadgeCheck,
  BarChart3,
  Bell,
  Check,
  CheckCircle2,
  CircleHelp,
  Clock3,
  FileSpreadsheet,
  KeyRound,
  ListChecks,
  LoaderCircle,
  LogOut,
  Moon,
  MoreHorizontal,
  PackageSearch,
  Plus,
  Search,
  Settings2,
  ScanLine,
  ShieldCheck,
  ShoppingBasket,
  Store,
  Sun,
  Users,
  X,
} from "lucide-react";
import { useEffect, useMemo, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useForm } from "react-hook-form";
import { z } from "zod";
import {
  ApiRequestError,
  apiFetch,
  formatDate,
  formatPrice,
  pageResults,
  refreshCsrfToken,
  setCsrfToken,
  type Account,
  type CollectionRun,
  type DashboardSummary,
  type ComparisonRow,
  type MappingCandidate,
  type MappingRecord,
  type Page,
  type ProductList,
  type Retailer,
  type Role,
} from "@/lib/api";
import { Trading, type Screen } from "./trading";
import { ChartLine, Percent, Target, PanelLeft, Radar } from "lucide-react";

type Section = Screen | "mappings" | "lists" | "markets" | "admin";
const MAPPING_PAGE_SIZE = 25;


const loginSchema = z.object({
  email: z.string().email("Informe um e-mail válido."),
  password: z.string().min(12, "A senha deve ter pelo menos 12 caracteres."),
  remember: z.boolean(),
});

type LoginValues = z.infer<typeof loginSchema>;

const changePasswordSchema = z.object({
  current_password: z.string().min(1, "Informe sua senha atual."),
  new_password: z.string().min(12, "A nova senha precisa ter pelo menos 12 caracteres."),
  confirm_password: z.string().min(1, "Confirme a nova senha."),
}).refine((values) => values.new_password === values.confirm_password, {
  path: ["confirm_password"],
  message: "As senhas novas não coincidem.",
});

type ChangePasswordValues = z.infer<typeof changePasswordSchema>;

const navigation: Array<{ id: Section; label: string; icon: typeof BarChart3; admin?: boolean }> = [
  { id: "unitary", label: "Comparação unitária", icon: ScanLine },
  { id: "overview", label: "Visão geral das listas", icon: BarChart3 },
  { id: "comparison", label: "Comparação por lista", icon: ArrowLeftRight },
  {id:"opportunities",label:"Oportunidades da lista",icon:Target},
  {id:"offers",label:"Promoções",icon:Percent},
  {id:"history",label:"Histórico por lista",icon:ChartLine},
  {id:"reports",label:"Relatórios de lista",icon:FileSpreadsheet},
  {id:"alerts",label:"Alertas",icon:Bell},
  {id:"automation",label:"Central de coletas",icon:Radar},
  { id: "lists", label: "Listas e importação", icon: ListChecks },
  { id: "markets", label: "Mercados", icon: Store },
  { id: "admin", label: "Administração", icon: Settings2, admin: true },
];
const navGroups: Partial<Record<Section, string>> = {
  unitary: "PREÇOS",
  overview: "LISTAS",
  reports: "ANÁLISE",
  automation: "OPERAÇÃO",
  admin: "SISTEMA",
};

function roleLabel(role: Role) {
  return { programador: "Programador", administrador: "Administrador", comprador: "Comprador" }[role];
}

function errorText(error: unknown) {
  return error instanceof Error ? error.message : "Não foi possível concluir a solicitação.";
}

async function loadSession(): Promise<Account | null> {
  await refreshCsrfToken();
  try {
    const response = await apiFetch<{ user: Account }>("auth/me/");
    return response.user;
  } catch (error) {
    if (error instanceof ApiRequestError && [401, 403].includes(error.status)) return null;
    throw error;
  }
}

export function Workspace() {
  const queryClient = useQueryClient();
  const session = useQuery({ queryKey: ["session"], queryFn: loadSession, retry: false });
  const [compact,setCompact]=useState(false)
  const [mappingShop,setMappingShop]=useState("pompeia-l02")
  const [section, setSection] = useState<Section>("overview");
  const [selectedListId, setSelectedListId] = useState<number | null>(null);
  const [theme, setTheme] = useState<"light" | "dark">("light");
  const [toast, setToast] = useState("");
  const [activeRun, setActiveRun] = useState<CollectionRun | null>(null);
  const [progress, setProgress] = useState<{ status: string; completed: number; total: number } | null>(null);
  const [searchTerm, setSearchTerm] = useState("");
  const [searchOpen, setSearchOpen] = useState(false);
  const [searchResults, setSearchResults] = useState<Array<{ product: ComparisonRow["product"] }>>([]);
  const [unitaryProduct,setUnitaryProduct]=useState<ComparisonRow["product"]|null>(null);
  const [searchError, setSearchError] = useState("");
  const [accountMenuOpen, setAccountMenuOpen] = useState(false);
  const [passwordDialogOpen, setPasswordDialogOpen] = useState(false);
  const [notificationsOpen, setNotificationsOpen] = useState(false);
  const [comparisonTextFilter, setComparisonTextFilter] = useState("");
  const [comparisonStateFilter, setComparisonStateFilter] = useState("todos");
  const [mappingSearchInput, setMappingSearchInput] = useState("");
  const [mappingSearch, setMappingSearch] = useState("");
  const [mappingPage, setMappingPage] = useState(1);
  const [mappingPageContext, setMappingPageContext] = useState<{ listId: number | null; search: string }>({ listId: null, search: "" });
  const [adminReloadKey, setAdminReloadKey] = useState(0);
  const searchInputRef = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const handleShortcut = (event: KeyboardEvent) => {
      if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
        event.preventDefault();
        searchInputRef.current?.focus();
        setSearchOpen(true);
      }
      if (event.key === "Escape") {
        setSearchOpen(false);
        setNotificationsOpen(false);
        setAccountMenuOpen(false);
        setPasswordDialogOpen(false);
      }
    };
    window.addEventListener("keydown", handleShortcut);
    return () => window.removeEventListener("keydown", handleShortcut);
  }, []);

  useEffect(() => {
    if (!activeRun) return;
    const stream = new EventSource(`/api/v1/execucoes/${activeRun.id}/progresso/`);
    const onProgress = (event: Event) => {
      const payload = JSON.parse((event as MessageEvent<string>).data) as {
        status: string;
        completed: number;
        total: number;
      };
      setProgress(payload);
      if (["concluida", "parcial", "falhou", "pausada"].includes(payload.status)) {
        stream.close();
        queryClient.invalidateQueries({ queryKey: ["comparison"] });
        queryClient.invalidateQueries({ queryKey: ["mappings"] });
        queryClient.invalidateQueries({ queryKey: ["markets"] });
        setToast(
          payload.status === "concluida"
            ? "Execução concluída. Os dados foram atualizados."
            : "Execução encerrada com itens pendentes de revisão.",
        );
      }
    };
    stream.addEventListener("progress", onProgress);
    stream.onerror = () => stream.close();
    return () => stream.close();
  }, [activeRun, queryClient]);

  const account = session.data;
  const listsQuery = useQuery({
    queryKey: ["lists"],
    queryFn: () => apiFetch<Page<ProductList> | ProductList[]>("listas/?limit=100"),
    enabled: Boolean(account),
  });
  const marketsQuery = useQuery({
    queryKey: ["markets"],
    queryFn: () => apiFetch<Page<Retailer> | Retailer[]>("mercados/?limit=100"),
    enabled: Boolean(account),
  });
  const lists = pageResults(listsQuery.data).filter((list) => !list.archived);
  const retailers = pageResults(marketsQuery.data).filter(s=>s.active).sort((a, b) => a.order - b.order);
  const activeListId = lists.some((list) => list.id === selectedListId)
    ? selectedListId
    : lists[0]?.id ?? null;

  const currentMappingPage = mappingPageContext.listId === activeListId && mappingPageContext.search === mappingSearch
    ? mappingPage
    : 1;

  useEffect(() => {
    const timeout = window.setTimeout(() => {
      setMappingSearch(mappingSearchInput.trim());
    }, 300);
    return () => window.clearTimeout(timeout);
  }, [mappingSearchInput]);

  const comparisonQuery = useQuery({
    queryKey: ["comparison", activeListId], refetchInterval: activeRun ? 15000 : 30000,
    queryFn: () =>
      apiFetch<{ results: ComparisonRow[]; count: number; dashboard: DashboardSummary }>(`listas/${activeListId}/comparacao/`),
    enabled: Boolean(account && activeListId),
  });
  const comparisonRows = comparisonQuery.data?.results ?? [];

  const mappingQuery = useQuery({
    queryKey: ["mappings", activeListId, mappingShop, mappingSearch, currentMappingPage],
    queryFn: () => {
      const params = new URLSearchParams({
        mercado: mappingShop,
        lista: String(activeListId),
        pendencias: "true",
        limit: String(MAPPING_PAGE_SIZE),
        offset: String((currentMappingPage - 1) * MAPPING_PAGE_SIZE),
      });
      if (mappingSearch.trim()) params.set("search", mappingSearch.trim());
      return apiFetch<Page<MappingRecord> | MappingRecord[]>(`mapeamentos/?${params.toString()}`);
    },
    enabled: Boolean(account && activeListId && section === "mappings"),
  });
  const candidateMappings = useMemo(() => pageResults(mappingQuery.data), [mappingQuery.data]);
  const mappingCount = mappingQuery.data && !Array.isArray(mappingQuery.data)
    ? mappingQuery.data.count
    : candidateMappings.length;

  const healthQuery = useQuery({
    queryKey: ["market-health"], refetchInterval: 60000,
    queryFn: () => apiFetch<Array<Record<string, unknown>>>("saude/mercados/"),
    enabled: Boolean(account && account.role !== "comprador" && section === "admin"),
  });

  const listMutation = useMutation({
    mutationFn: async ({ listId, kind }: { listId: number; kind: "atualizar" | "mapear" }) =>
      apiFetch<CollectionRun>(`listas/${listId}/${kind}/`, { method: "POST", body: "{}" }),
    onSuccess: (run) => {
      setActiveRun(run);
      setProgress({ status: run.status, completed: run.completed_jobs, total: run.total_jobs });
      setToast(run.total_jobs ? "Execução iniciada. Acompanhe o progresso aqui." : "Não há IDs confirmados para coletar nesta lista.");
    },
    onError: (error) => setToast(errorText(error)),
  });

  const logoutMutation = useMutation({
    mutationFn: () => apiFetch<void>("auth/logout/", { method: "POST", body: "{}" }),
    onSuccess: () => {
      setCsrfToken("");
      setActiveRun(null);
      queryClient.clear();
      void queryClient.invalidateQueries({ queryKey: ["session"] });
    },
  });

  const changePasswordMutation = useMutation({
    mutationFn: (values: ChangePasswordValues) =>
      apiFetch<{ status: string }>("auth/password/", {
        method: "POST",
        body: JSON.stringify(values),
      }),
    onSuccess: () => {
      setPasswordDialogOpen(false);
      setAccountMenuOpen(false);
      setToast("Senha alterada com sucesso.");
    },
  });

  const loginMutation = useMutation({
    mutationFn: async (values: LoginValues) => {
      await refreshCsrfToken();
      const response = await apiFetch<{ user: Account; csrfToken: string }>("auth/login/", {
        method: "POST",
        body: JSON.stringify(values),
      });
      setCsrfToken(response.csrfToken);
      return response.user;
    },
    onSuccess: (user) => {
      queryClient.setQueryData(["session"], user);
      setToast(`Sessão iniciada para ${user.display_name}.`);
    },
  });

  const onSearch = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!searchTerm.trim()) return;
    setSearchError("");
    setSearchOpen(true);
    try {
      const result = await apiFetch<{ results: Array<{ product: ComparisonRow["product"] }> }>(
        `busca/?q=${encodeURIComponent(searchTerm.trim())}`,
      );
      setSearchResults(result.results);
      if (result.results.length === 1) {
        setUnitaryProduct(result.results[0]!.product);
        setSection("unitary");
        setSearchOpen(false);
      }
    } catch (error) {
      setSearchResults([]);
      setSearchError(errorText(error));
    }
  };

  const runAction = (kind: "atualizar" | "mapear") => {
    if (!activeListId) {
      setToast("Crie ou selecione uma lista primeiro.");
      return;
    }
    listMutation.mutate({ listId: activeListId, kind });
  };

  const toggleTheme = () => {
    setTheme((current) => current === "light" ? "dark" : "light");
  };

  if (session.isLoading) return <div className="boot-screen"><LoaderCircle className="spin" size={28} />Carregando Busca-Preço…</div>;
  if (session.isError) {
    return (
      <div className="boot-screen error-screen">
        <CircleHelp size={28} />
        <strong>Não foi possível conectar à API.</strong>
        <span>{errorText(session.error)}</span>
        <button className="button button-primary" onClick={() => void session.refetch()}>Tentar novamente</button>
      </div>
    );
  }
  if (!account) return <LoginScreen error={loginMutation.error} busy={loginMutation.isPending} onSubmit={(values) => loginMutation.mutate(values)} />;

  const activeList = lists.find((list) => list.id === activeListId) ?? null;
  const notificationSummary = comparisonRows.reduce((counts, row) => {
    for (const cell of row.cells) {
      if (cell.state === "preco_provisorio") counts.provisional += 1;
      else if (cell.state === "revisar_mapeamento") counts.review += 1;
      else if (cell.state === "pendente_mapeamento") counts.noCandidate += 1;
      else if (cell.state === "desatualizado") counts.stale += 1;
    }
    return counts;
  }, { provisional: 0, review: 0, noCandidate: 0, stale: 0 });
  const notificationCount = Object.values(notificationSummary).reduce((total, count) => total + count, 0);
  const visibleNav = navigation.filter((item) => !item.admin || account.role !== "comprador");

  return (
    <div className={compact?"app-shell slim":"app-shell"} data-theme={theme}>
      <aside className="sidebar">
        <div className="brand-lockup">
          <div className="brand-mark"><ShoppingBasket size={21} strokeWidth={2.4} /></div>
          <div><strong>busca<span>preço</span></strong><small>INTELIGÊNCIA DE COMPRAS</small></div>
        </div>
        <div className="workspace-switcher">
          <div className="workspace-avatar">SP</div>
          <div className="workspace-copy"><strong>Supermercado Pompeia</strong><small>Compras · Loja 02</small></div>
        </div>
        <nav className="sidebar-nav" aria-label="Navegação principal">

          {visibleNav.map((item) => {
            const Icon = item.icon;
            const group = navGroups[item.id];
            return (
              <div key={item.id}>{group && <div className="nav-caption">{group}</div>}
              <button title={item.label} aria-label={item.label} className={`nav-item ${section === item.id ? "active" : ""}`} onClick={() => {setSection(item.id);setComparisonTextFilter("");setComparisonStateFilter("todos")}}>
                <Icon size={17} strokeWidth={1.8} />
                <span>{item.label}</span>
                {item.id === "mappings" && mappingCount>0 && <span className="nav-count">{mappingQuery.data ? mappingCount.toLocaleString("pt-BR") : ""}</span>}
              </button></div>
            );
          })}
        </nav>
        <div className="sidebar-footer">
          <div className="sidebar-status"><span className="status-dot" />API conectada</div>
          <div className="sidebar-user">
            <div className="user-avatar">{account.display_name.slice(0, 1).toUpperCase()}</div>
            <div className="user-copy"><strong>{account.display_name}</strong><small>{roleLabel(account.role)}</small></div>
            <button className="icon-button sidebar-logout" aria-label="Sair" onClick={() => logoutMutation.mutate()}><LogOut size={16} /></button>
          </div>
        </div>
      </aside>

      <div className="app-main">
        <header className="topbar">
          <button className="icon-button collapse-nav" aria-label="Alternar menu" onClick={()=>setCompact(!compact)}><PanelLeft size={18}/></button><div className="breadcrumb"><span>Compras</span><span className="crumb-slash">/</span><strong>{navigation.find((item) => item.id === section)?.label}</strong></div>
          <div className="topbar-actions">
            <form className="global-search" onSubmit={onSearch} role="search">
              <Search size={16} />
              <input ref={searchInputRef} value={searchTerm} onChange={(event) => setSearchTerm(event.target.value)} onFocus={() => setSearchOpen(true)} placeholder="Comparar produto por nome, ERP ou EAN" aria-label="Buscar produto ou código ERP" />
              <kbd>⌘ K</kbd>
            </form>
            <button className="icon-button theme-button" onClick={toggleTheme} aria-label={theme === "light" ? "Ativar tema escuro" : "Ativar tema claro"}>
              {theme === "light" ? <Moon size={17} /> : <Sun size={17} />}
            </button>
            <div className="notification-wrap">
              <button
                className="icon-button notification-button"
                aria-label={notificationCount ? `Pendências, ${notificationCount} células` : "Pendências"}
                aria-expanded={notificationsOpen}
                aria-controls="notifications-panel"
                onClick={() => { setNotificationsOpen((open) => !open); setAccountMenuOpen(false); }}
              >
                <Bell size={17} />
                {notificationCount > 0 && <span className="notification-badge">{notificationCount > 99 ? "99+" : notificationCount}</span>}
              </button>
              {notificationsOpen && (
                <section className="notification-popover" id="notifications-panel" aria-label="Pendências da lista atual">
                  <div className="popover-heading"><div><span className="eyebrow">LISTA ATIVA</span><strong>Pendências</strong></div><button className="icon-button" aria-label="Fechar pendências" onClick={() => setNotificationsOpen(false)}><X size={14} /></button></div>
                  {!activeList ? <p className="empty-inline">Selecione ou crie uma lista para ver pendências.</p> : comparisonQuery.isLoading ? <p className="empty-inline">Carregando situação da lista…</p> : comparisonQuery.isError ? <div className="notification-load-error"><p className="inline-error">{errorText(comparisonQuery.error)}</p><button className="button button-secondary small-button" onClick={() => void comparisonQuery.refetch()}>Tentar novamente</button></div> : notificationCount === 0 ? <p className="empty-inline">Nenhuma pendência nesta lista.</p> : (
                    <div className="notification-items">
                      {notificationSummary.review > 0 && <button className="notification-item" onClick={() => { setSection("automation"); setNotificationsOpen(false); }}><strong>{notificationSummary.review.toLocaleString("pt-BR")}</strong><span>vínculos em processamento automático</span><small>Acompanhar coletas</small></button>}
                      {notificationSummary.provisional > 0 && <button className="notification-item" onClick={() => { setComparisonTextFilter(""); setComparisonStateFilter("preco_provisorio"); setSection("comparison"); setNotificationsOpen(false); }}><strong>{notificationSummary.provisional.toLocaleString("pt-BR")}</strong><span>preços provisórios encontrados</span><small>Acompanhar o vínculo e a coleta direta</small></button>}
                      {notificationSummary.noCandidate > 0 && <button className="notification-item" onClick={() => { setSection("automation"); setNotificationsOpen(false); }}><strong>{notificationSummary.noCandidate.toLocaleString("pt-BR")}</strong><span>buscas pendentes na fila automática</span><small>Nova tentativa no próximo ciclo</small></button>}
                      {notificationSummary.stale > 0 && <button className="notification-item" onClick={() => { setNotificationsOpen(false); runAction("atualizar"); }}><strong>{notificationSummary.stale.toLocaleString("pt-BR")}</strong><span>preços desatualizados</span><small>Atualizar a lista</small></button>}
                    </div>
                  )}
                </section>
              )}
            </div>
            <div className="account-menu-wrap">
              <button
                className="top-user-avatar"
                aria-label={`Conta de ${account.display_name}`}
                aria-expanded={accountMenuOpen}
                aria-controls="account-menu"
                onClick={() => { setAccountMenuOpen((open) => !open); setNotificationsOpen(false); }}
              >{account.display_name.slice(0, 1).toUpperCase()}</button>
              {accountMenuOpen && <div className="account-popover" id="account-menu">
                <div className="account-popover-user"><strong>{account.display_name}</strong><span>{account.email}</span><small>{roleLabel(account.role)}</small></div>
                <button onClick={() => { setAccountMenuOpen(false); changePasswordMutation.reset(); setPasswordDialogOpen(true); }}><KeyRound size={14} />Trocar senha</button>
                <button onClick={() => { setAccountMenuOpen(false); logoutMutation.mutate(); }}><LogOut size={14} />Sair</button>
              </div>}
            </div>
          </div>
          {searchOpen && searchTerm && (
            <div className="search-popover">
              <div className="search-popover-head"><strong>Resultados do catálogo</strong><button className="icon-button" onClick={() => setSearchOpen(false)} aria-label="Fechar busca"><X size={15} /></button></div>
              {searchError ? <p className="inline-error">{searchError}</p> : searchResults.length ? searchResults.slice(0, 8).map(({ product }) => (
                <button key={product.id} className="search-result" onClick={() => { setUnitaryProduct(product); setSection("unitary"); setSearchOpen(false); }}>
                  <span className="search-result-code">{product.erp_code}</span><span>{product.description}</span>
                </button>
              )) : <p className="empty-inline">Digite e pressione Enter para pesquisar.</p>}
            </div>
          )}
        </header>

        <main className="content-area">
          {activeRun && (
            <div className="run-banner">
              <div className="run-icon"><Activity size={17} /></div>
              <div className="run-copy"><strong>{activeRun.kind === "mapeamento" ? "Mapeamento em andamento" : "Atualização de preços em andamento"}</strong><span>{progress ? `${progress.completed} de ${progress.total} tarefas processadas` : "Aguardando o worker"}</span></div>
              <div className="run-progress-track"><span style={{ width: `${progress?.total ? Math.min(100, (progress.completed / progress.total) * 100) : 4}%` }} /></div>
              <span className="run-state">{progress?.status || activeRun.status}</span>
              <button className="icon-button" onClick={() => setActiveRun(null)} aria-label="Fechar progresso"><X size={15} /></button>
            </div>
          )}
          {toast && <div className="toast-message" role="status"><CheckCircle2 size={16} />{toast}<button onClick={() => setToast("")} aria-label="Fechar aviso"><X size={14} /></button></div>}
          {section!=="mappings" && section!=="admin" && section!=="lists" && section!=="markets" &&
            <Trading filter={v=>{setComparisonTextFilter("");setComparisonStateFilter(v);setSection("comparison")}} key={[account.id,activeListId,section,comparisonTextFilter,comparisonStateFilter,unitaryProduct?.id].join("-")} user={account} list={activeList} lists={lists} selectList={setSelectedListId} screen={section} navigate={setSection} rows={comparisonRows} shops={retailers} loading={comparisonQuery.isLoading||listsQuery.isLoading} error={comparisonQuery.error||listsQuery.error} update={()=>runAction("atualizar")} dashboard={comparisonQuery.data?.dashboard} reload={()=>{void Promise.all([queryClient.invalidateQueries({queryKey:["comparison"]}),queryClient.invalidateQueries({queryKey:["series"]}),queryClient.invalidateQueries({queryKey:["operations"]}),queryClient.invalidateQueries({queryKey:["markets"]})]).then(()=>setToast("Painel recarregado."))}} query={comparisonTextFilter} initialFilter={comparisonStateFilter} toast={setToast} initialProduct={unitaryProduct} onChooseProduct={product=>setUnitaryProduct(product)}/>} 
          {section === "mappings" && (
            <MappingPage key={mappingShop} mappingShop={mappingShop} changeShop={(shop)=>{setMappingShop(shop);setMappingPage(1)}}
              list={activeList}
              rows={candidateMappings}
              retailers={retailers}
              loading={mappingQuery.isFetching}
              error={mappingQuery.error}
              filter={mappingSearchInput}
              page={currentMappingPage}
              pageCount={Math.max(1, Math.ceil(mappingCount / MAPPING_PAGE_SIZE))}
              totalCount={mappingCount}
              onFilterChange={setMappingSearchInput}
              onPageChange={(page) => { setMappingPageContext({ listId: activeListId, search: mappingSearch }); setMappingPage(page); }}
              onReload={() => void mappingQuery.refetch()}
              onToast={setToast}
              onUpdate={() => runAction("mapear")}
              invalidate={() => {
                void queryClient.invalidateQueries({ queryKey: ["mappings"] });
                void queryClient.invalidateQueries({ queryKey: ["comparison"] });
              }}
            />
          )}
          {section === "lists" && (
            <ListsPage
              lists={lists}
              loading={listsQuery.isLoading}
              error={listsQuery.error}
              selectedListId={activeListId}
              onSelectList={setSelectedListId}
              onReload={() => void listsQuery.refetch()}
              onToast={setToast}
              onStartRun={(run) => {
                if (!run.total_jobs) return;
                setActiveRun(run);
                setProgress({ status: run.status, completed: run.completed_jobs, total: run.total_jobs });
              }}
              invalidate={() => {
                void queryClient.invalidateQueries({ queryKey: ["lists"] });
                void queryClient.invalidateQueries({ queryKey: ["comparison"] });
                void queryClient.invalidateQueries({ queryKey: ["mappings"] });
              }}
            />
          )}
          {section === "markets" && <MarketsPage markets={retailers} loading={marketsQuery.isLoading} error={marketsQuery.error} onReload={() => void marketsQuery.refetch()} />}
          {section === "admin" && (
            <AdminPage account={account} health={healthQuery.data ?? []} loading={healthQuery.isLoading} healthError={healthQuery.error} onReloadHealth={() => void healthQuery.refetch()} reloadKey={adminReloadKey} onReload={() => setAdminReloadKey((key) => key + 1)} onToast={setToast} />
          )}
        </main>
      </div>
      {passwordDialogOpen && <ChangePasswordDialog
        busy={changePasswordMutation.isPending}
        error={changePasswordMutation.error}
        onClose={() => { setPasswordDialogOpen(false); changePasswordMutation.reset(); }}
        onSubmit={(values) => changePasswordMutation.mutate(values)}
      />}
    </div>
  );
}

function LoginScreen({
  error,
  busy,
  onSubmit,
}: {
  error: unknown;
  busy: boolean;
  onSubmit: (values: LoginValues) => void;
}) {
  const { register, handleSubmit, formState: { errors } } = useForm<LoginValues>({
    resolver: zodResolver(loginSchema),
    defaultValues: { email: "", password: "", remember: true },
  });

  return (
    <div className="login-screen">
      <div className="login-story">
        <div className="brand-lockup light-lockup"><div className="brand-mark"><ShoppingBasket size={21} /></div><div><strong>busca<span>preço</span></strong><small>INTELIGÊNCIA DE COMPRAS</small></div></div>
        <div className="login-story-content">
          <div className="eyebrow light-eyebrow"><span /> COMPRAS COM MAIS CONTEXTO</div>
          <h1>O preço certo<br />muda a conversa.</h1>
          <p>Compare os mercados da região com dados ligados ao produto correto e à unidade certa.</p>
          <div className="login-market-stack"><div><Store size={15} />Super Pompeia <span>Referência</span></div><div><Store size={15} />Super Líder <span>2 unidades</span></div><div><Store size={15} />Tauste · Confiança · Atacadão <span>Região</span></div></div>
        </div>
        <span className="login-footnote">AMBIENTE INTERNO · SUPERMERCADO POMPEIA</span>
      </div>
      <div className="login-panel">
        <form className="login-card" onSubmit={handleSubmit(onSubmit)}>
          <span className="eyebrow">ACESSO AO SISTEMA</span>
          <h2>Boas-vindas</h2>
          <p>Entre com a conta da equipe de compras.</p>
          <label className="field-label" htmlFor="email">E-mail</label>
          <input id="email" className="text-input" type="email" autoComplete="username" placeholder="nome@empresa.com.br" {...register("email")} />
          {errors.email && <span className="field-error">{errors.email.message}</span>}
          <label className="field-label" htmlFor="password">Senha</label>
          <input id="password" className="text-input" type="password" autoComplete="current-password" placeholder="Mínimo de 12 caracteres" {...register("password")} />
          {errors.password && <span className="field-error">{errors.password.message}</span>}
          <label className="remember-row"><input type="checkbox" {...register("remember")} /> Manter conectado por 30 dias</label>
          {error ? <div className="form-error" role="alert">{errorText(error)}</div> : null}
          <button className="button button-primary login-submit" type="submit" disabled={busy}>{busy ? <LoaderCircle className="spin" size={17} /> : null}Entrar</button>
          <div className="login-security"><ShieldCheck size={15} /> Sessão protegida e acesso registrado</div>
        </form>
        <span className="login-support">Precisa de acesso? Solicite uma conta ao administrador.</span>
      </div>
    </div>
  );
}

function ChangePasswordDialog({
  busy,
  error,
  onClose,
  onSubmit,
}: {
  busy: boolean;
  error: unknown;
  onClose: () => void;
  onSubmit: (values: ChangePasswordValues) => void;
}) {
  const { register, handleSubmit, formState: { errors } } = useForm<ChangePasswordValues>({
    resolver: zodResolver(changePasswordSchema),
    defaultValues: { current_password: "", new_password: "", confirm_password: "" },
  });

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="change-password-title">
        <div className="modal-heading"><div className="modal-icon"><KeyRound size={17} /></div><div><span className="eyebrow">SEGURANÇA DA CONTA</span><h2 id="change-password-title">Trocar senha</h2></div><button type="button" className="icon-button" aria-label="Fechar" onClick={onClose} disabled={busy}><X size={15} /></button></div>
        <p className="modal-description">Confirme sua senha atual e escolha uma senha nova com pelo menos 12 caracteres.</p>
        <form className="password-change-form" onSubmit={handleSubmit(onSubmit)}>
          <label className="field-label" htmlFor="current-password">Senha atual</label>
          <input id="current-password" className="text-input" type="password" autoComplete="current-password" autoFocus {...register("current_password")} />
          {errors.current_password && <span className="field-error">{errors.current_password.message}</span>}
          <label className="field-label" htmlFor="new-password">Nova senha</label>
          <input id="new-password" className="text-input" type="password" autoComplete="new-password" {...register("new_password")} />
          {errors.new_password && <span className="field-error">{errors.new_password.message}</span>}
          <label className="field-label" htmlFor="confirm-password">Confirmar nova senha</label>
          <input id="confirm-password" className="text-input" type="password" autoComplete="new-password" {...register("confirm_password")} />
          {errors.confirm_password && <span className="field-error">{errors.confirm_password.message}</span>}
          {error ? <p className="password-change-error" role="alert">{errorText(error)}</p> : null}
          <div className="modal-actions"><button type="button" className="button button-secondary" onClick={onClose} disabled={busy}>Cancelar</button><button type="submit" className="button button-primary" disabled={busy}>{busy ? <LoaderCircle size={15} className="spin" /> : <Check size={15} />}Salvar nova senha</button></div>
        </form>
      </section>
    </div>
  );
}

function NotSoldConfirmDialog({
  mapping,
  busy,
  onClose,
  onConfirm,
}: {
  mapping: MappingRecord;
  busy: boolean;
  onClose: () => void;
  onConfirm: () => void;
}) {
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose(); }}>
      <section className="modal-card" role="dialog" aria-modal="true" aria-labelledby="not-sold-title" aria-describedby="not-sold-description">
        <div className="modal-heading">
          <div className="modal-icon modal-icon-warning"><AlertTriangle size={17} /></div>
          <div><span className="eyebrow">REVISÃO DO PRODUTO</span><h2 id="not-sold-title">Confirmar ausência do produto</h2></div>
        </div>
        <p className="modal-description" id="not-sold-description">
          Confirma que “{mapping.product.description}” não está à venda em {mapping.retailer.name}? Ao confirmar, o vínculo e o preço salvos para esta unidade serão removidos.
        </p>
        <div className="modal-actions">
          <button type="button" className="button button-secondary" onClick={onClose} disabled={busy} autoFocus>Cancelar</button>
          <button type="button" className="button button-primary" onClick={onConfirm} disabled={busy}>{busy ? <LoaderCircle size={15} className="spin" /> : <X size={15} />}Confirmar ausência</button>
        </div>
      </section>
    </div>
  );
}

function PageHeading({
  eyebrow,
  title,
  description,
  actions,
}: {
  eyebrow: string;
  title: string;
  description: string;
  actions?: ReactNode;
}) {
  return (
    <div className="page-heading">
      <div><span className="eyebrow">{eyebrow}</span><h1>{title}</h1><p>{description}</p></div>
      {actions && <div className="page-actions">{actions}</div>}
    </div>
  );
}

function MappingPage({mappingShop,changeShop,
  list,
  rows,
  retailers,
  loading,
  error,
  filter,
  page,
  pageCount,
  totalCount,
  onFilterChange,
  onPageChange,
  onReload,
  onToast,
  onUpdate,
  invalidate,
}: {
  mappingShop:string;changeShop:(value:string)=>void;list: ProductList | null;
  rows: MappingRecord[];
  retailers: Retailer[];
  loading: boolean;
  error: unknown;
  filter: string;
  page: number;
  pageCount: number;
  totalCount: number;
  onFilterChange: (value: string) => void;
  onPageChange: (value: number) => void;
  onReload: () => void;
  onToast: (message: string) => void;
  onUpdate: () => void;
  invalidate: () => void;
}) {
  const [pasteProduct, setPasteProduct] = useState("");
  const [pasteUrl, setPasteUrl] = useState("");
  const [workingId, setWorkingId] = useState<number | null>(null);
  const [pendingNotSold, setPendingNotSold] = useState<MappingRecord | null>(null);
  const [selectedCandidates, setSelectedCandidates] = useState<number[]>([]);
  const [batchPreview, setBatchPreview] = useState<{preview_token: string; results: Array<{candidate_id: number; product: string; retailer: string; candidate: string; vetoes: string[]}>} | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);
  const groupName = (mapping: MappingRecord) => mapping.candidates?.[0]?.brand || mapping.product.description.split(/\s+/)[0];
  const groups = Array.from(new Set(rows.filter(m => m.candidates?.[0] && !m.candidates[0]?.vetoes.length && m.status !== "confirmado").map(groupName))).sort();
  const toggleCandidate = (id: number) => {
    setBatchPreview(null);
    setSelectedCandidates(previous => previous.includes(id) ? previous.filter(value => value !== id) : [...previous, id]);
  };
  const selectGroup = (group: string) => {
    const ids = rows.filter(m => groupName(m) === group && m.status !== "confirmado" && m.candidates?.[0] && !m.candidates[0]?.vetoes.length).map(m => m.candidates?.[0]?.id).filter((id): id is number => id !== undefined);
    setSelectedCandidates(previous => Array.from(new Set([...previous, ...ids])).slice(0, 250));
    setBatchPreview(null);
  };
  const previewBatch = async () => {
    setBatchBusy(true);
    try {
      setBatchPreview(await apiFetch<NonNullable<typeof batchPreview>>("mapeamentos/confirmar-em-lote/previa/", {method: "POST", body: JSON.stringify({candidate_ids: selectedCandidates})}));
    } catch (error) { onToast(errorText(error)); } finally { setBatchBusy(false); }
  };
  const confirmBatch = async () => {
    if (!batchPreview) return;
    setBatchBusy(true);
    try {
      const result = await apiFetch<{confirmed: number}>("mapeamentos/confirmar-em-lote/", {method: "POST", body: JSON.stringify({candidate_ids: selectedCandidates, preview_token: batchPreview.preview_token})});
      onToast(`${result.confirmed} vínculos confirmados.`);
      setSelectedCandidates([]);
      setBatchPreview(null);
      invalidate();
    } catch (error) { onToast(errorText(error)); } finally { setBatchBusy(false); }
  };
  const selectedShop = retailers.find((retailer) => retailer.slug === mappingShop);
  const listItemsQuery = useQuery({
    queryKey: ["list-items", list?.id],
    queryFn: () => apiFetch<Array<{ id: number; product: { id: number; erp_code: string; description: string } }>>(`listas/${list?.id}/itens/`),
    enabled: Boolean(list?.id),
  });
  const listProducts = listItemsQuery.data ?? [];

  const confirmCandidate = async (mapping: MappingRecord, candidate: MappingCandidate, equivalence = "exato") => {
    setWorkingId(candidate.id);
    try {
      await apiFetch(`mapeamentos/${mapping.id}/confirmar/`, { method: "POST", body: JSON.stringify({ candidate_id: candidate.id, equivalence }) });
      onToast(`ID ${candidate.external_id} confirmado para ${mapping.product.erp_code}.`);
      invalidate();
    } catch (requestError) {
      onToast(errorText(requestError));
    } finally {
      setWorkingId(null);
    }
  };

  const rejectCandidate = async (mapping: MappingRecord, candidate: MappingCandidate) => {
    setWorkingId(candidate.id);
    try {
      await apiFetch(`mapeamentos/${mapping.id}/rejeitar/`, { method: "POST", body: JSON.stringify({ candidate_id: candidate.id }) });
      onToast("Candidato rejeitado.");
      invalidate();
    } catch (requestError) {
      onToast(errorText(requestError));
    } finally {
      setWorkingId(null);
    }
  };

  const reviewAction = async (mapping: MappingRecord, action: string, payload: Record<string, unknown>) => {
    setWorkingId(-mapping.id);
    try {
      await apiFetch(`mapeamentos/${mapping.id}/${action}/`, { method: "POST", body: JSON.stringify(payload) });
      onToast(action === "preco-manual" ? "Leitura manual registrada." : "Sugestões rejeitadas. O produto continua em revisão.");
      invalidate();
      return true;
    } catch (error) {
      onToast(errorText(error));
      return false;
    } finally {
      setWorkingId(null);
    }
  };

  const markNotSold = (mapping: MappingRecord) => setPendingNotSold(mapping);

  const confirmNotSold = async () => {
    if (!pendingNotSold) return;
    const mapping = pendingNotSold;
    setWorkingId(-mapping.id);
    try {
      await apiFetch(`mapeamentos/${mapping.id}/nao-vendido/`, { method: "POST", body: "{}" });
      onToast("Produto marcado como não vendido nesta unidade.");
      invalidate();
    } catch (requestError) {
      onToast(errorText(requestError));
    } finally {
      setWorkingId(null);
      setPendingNotSold(null);
    }
  };

  const addProductLink = async (mapping: MappingRecord, url: string): Promise<boolean> => {
    setWorkingId(-mapping.id);
    try {
      const result = await apiFetch<MappingCandidate>("mapeamentos/colar-url/", {
        method: "POST",
        body: JSON.stringify({ product_id: mapping.product.id, retailer_id: mapping.retailer.id, url }),
      });
      onToast(`URL lida como “${result.name}”. Confira o produto e confirme o ID para criar o vínculo.`);
      invalidate();
      return true;
    } catch (requestError) {
      onToast(errorText(requestError));
      return false;
    } finally {
      setWorkingId(null);
    }
  };

  const pasteLink = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!selectedShop) {
      onToast("A unidade selecionada não está disponível.");
      return;
    }
    setWorkingId(-1);
    try {
      const result = await apiFetch<MappingCandidate>("mapeamentos/colar-url/", {
        method: "POST",
        body: JSON.stringify({ product_id: Number(pasteProduct), retailer_id: selectedShop.id, url: pasteUrl }),
      });
      onToast(`URL lida como “${result.name}”. Confira o produto e confirme o ID para criar o vínculo.`);
      setPasteUrl("");
      invalidate();
    } catch (requestError) {
      onToast(errorText(requestError));
    } finally {
      setWorkingId(null);
    }
  };

  return (
    <>
      <PageHeading eyebrow="CADASTRO · EXCEÇÕES" title="Mapeamento de produtos" description="A busca roda automaticamente quando os produtos entram na lista. Os casos pendentes voltam à busca automática. A intervenção é opcional." actions={<button className="button button-primary" onClick={onUpdate} disabled={!list}><PackageSearch size={16} />Pesquisar pendências</button>} />
      <select className="text-input shop-picker" aria-label="Escolher mercado" value={mappingShop} onChange={e=>changeShop(e.target.value)}>{retailers.map(shop=><option key={shop.id} value={shop.slug}>{shop.name}</option>)}</select><div className="mapping-callout"><div className="callout-icon"><ShieldCheck size={18} /></div><div><strong>Identificação e preço automáticos</strong><p>Correspondências exatas e únicas são vinculadas e coletadas sem confirmação manual. Uma busca vazia gera uma nova tentativa.</p></div><span>{list?.item_count ?? 0} produtos na lista</span></div>
      <div className="mapping-layout">
        <section className="panel mapping-queue-panel">
          <div className="panel-heading mapping-heading"><div><span className="eyebrow">CADASTRO · EXCEÇÕES</span><h2>Produtos para revisar</h2></div><div className="mapping-heading-tools"><label className="table-search"><Search size={15} /><input value={filter} onChange={(event) => onFilterChange(event.target.value)} placeholder="Filtrar produtos" /></label><button className="icon-button" onClick={onReload} aria-label="Atualizar fila"><Activity size={16} /></button></div></div>
          <div className="review-controls">
            <select className="text-input" aria-label="Selecionar grupo por marca ou família" value="" onChange={event => selectGroup(event.target.value)}>
              <option value="">Selecionar grupo por marca ou família</option>
              {groups.map(group => <option key={group} value={group}>{group}</option>)}
            </select>
            <button className="button button-secondary small-button" disabled={!selectedCandidates.length || batchBusy} onClick={() => void previewBatch()}>Prévia do lote ({selectedCandidates.length})</button>
            {!!selectedCandidates.length && <button className="button button-quiet small-button" onClick={() => {setSelectedCandidates([]); setBatchPreview(null);}}>Limpar seleção</button>}
          </div>
          {batchPreview && <div className="manual-reading">
            <strong>Confira os vínculos do lote</strong>
            {batchPreview.results.map(row => <div key={row.candidate_id}>{row.product} · {row.retailer} → {row.candidate}{row.vetoes.length ? ` · ${row.vetoes.join(", ")}` : ""}</div>)}
            <button className="button button-primary small-button" disabled={batchBusy || batchPreview.results.some(row => row.vetoes.length > 0)} onClick={() => void confirmBatch()}>Confirmar lote</button>
          </div>}
          {loading ? <div className="table-loading"><LoaderCircle size={17} className="spin" />Carregando candidatos…</div> : error ? <EmptyState title="Falha ao carregar mapeamentos" copy={errorText(error)} action={<button className="button button-secondary" onClick={onReload}>Tentar novamente</button>} /> : rows.length === 0 ? <EmptyState title={filter ? "Nenhum resultado" : "Nenhuma exceção para revisar"} copy={filter ? "Não há mapeamentos com esse filtro nesta lista." : "Os produtos foram identificados automaticamente ou marcados como não encontrados. Só aparecem aqui casos ambíguos e falhas de busca."} action={!filter && totalCount === 0 && <button className="button button-secondary" onClick={onUpdate}><PackageSearch size={15} />Pesquisar pendências</button>} /> : (
            <div className="mapping-list">{rows.map((mapping) => (
              <MappingCard key={mapping.id} mapping={mapping} candidates={mapping.candidates ?? []} selectedCandidates={selectedCandidates} onToggleCandidate={toggleCandidate} workingId={workingId} onConfirm={confirmCandidate} onReject={rejectCandidate} onReview={reviewAction} onNotSold={markNotSold} onAddProductLink={addProductLink} />
            ))}</div>
          )}
          <div className="panel-footer mapping-footer"><span>{loading ? "Atualizando resultados…" : `Exibindo ${totalCount ? (page - 1) * MAPPING_PAGE_SIZE + 1 : 0}–${Math.min(page * MAPPING_PAGE_SIZE, totalCount)} de ${totalCount.toLocaleString("pt-BR")} mapeamentos`}</span><div className="mapping-pagination"><button className="button button-quiet small-button" disabled={page <= 1 || loading} onClick={() => onPageChange(page - 1)}>Anterior</button><span>{loading ? `Página ${page}` : `Página ${page} de ${pageCount}`}</span><button className="button button-quiet small-button" disabled={page >= pageCount || loading} onClick={() => onPageChange(page + 1)}>Próxima</button></div></div>
        </section>
        <aside className="panel paste-link-panel">
          <span className="eyebrow">AÇÃO MANUAL</span><h2>Colar link de produto</h2><p>Use quando encontrar o item no site e quiser adicionar a URL para revisão.</p>
          <form onSubmit={pasteLink}>
            <label className="field-label" htmlFor="paste-product">Produto mestre da lista</label><select required id="paste-product" className="text-input" value={pasteProduct} onChange={(event) => setPasteProduct(event.target.value)}><option value="">Selecione o produto</option>{listProducts.map((item) => <option key={item.product.id} value={item.product.id}>{item.product.erp_code} · {item.product.description}</option>)}</select>
            <label className="field-label" htmlFor="paste-retailer">Unidade do mercado</label><input id="paste-retailer" className="text-input" value={selectedShop ? `${selectedShop.name} · ${selectedShop.unit}` : "Unidade Pompéia indisponível"} readOnly />
            <label className="field-label" htmlFor="paste-url">URL pública do produto</label><input required id="paste-url" type="url" className="text-input" value={pasteUrl} onChange={(event) => setPasteUrl(event.target.value)} placeholder="https://…" />
            <button className="button button-secondary full-width" type="submit" disabled={workingId === -1 || !selectedShop}>{workingId === -1 ? <LoaderCircle className="spin" size={15} /> : <Plus size={15} />}Adicionar link para revisão</button>
          </form>
          <div className="manual-link-note"><ShieldCheck size={14} />O domínio é conferido antes de armazenar o link.</div>
        </aside>
      </div>
      {pendingNotSold && <NotSoldConfirmDialog
        mapping={pendingNotSold}
        busy={workingId === -pendingNotSold.id}
        onClose={() => setPendingNotSold(null)}
        onConfirm={() => { void confirmNotSold(); }}
      />}
    </>
  );
}

function LlamaCorrelation({evidence}: {evidence: Record<string, unknown>}) {
  const result = evidence.correlacao_llama as {
    tipo?: string; nome?: string; preco?: string | null; unidade?: string;
    motivo?: string; url?: string; consultado_em?: string; preco_status?: string;
  } | undefined;
  if (!result) return null;
  const labels: Record<string, string> = {
    exato: "Exato", correlato: "Correlato", parecido: "Parecido", nenhum: "Sem relação identificada",
  };
  return <div className="manual-reading">
    <strong>Llama · {labels[result.tipo || ""] || "Revisar"}</strong>
    {result.nome && <div>{result.nome}</div>}
    {result.preco
      ? <div>Valor do item {result.tipo === "exato" ? "exato" : "semelhante"} · {formatPrice(result.preco)}
          {result.unidade ? ` / ${result.unidade}` : ""}</div>
      : <div>Preço não confirmado{result.preco_status ? ` · ${result.preco_status}` : ""}</div>}
    {result.motivo && <small>{result.motivo}</small>}
    {result.url?.startsWith("https://") && <a href={result.url} target="_blank" rel="noreferrer">Ver produto ↗</a>}
    {result.consultado_em && <small>Consultado em {new Date(result.consultado_em).toLocaleString("pt-BR")}</small>}
  </div>;
}

function MappingCard({
  mapping,
  candidates,
  selectedCandidates,
  onToggleCandidate,
  workingId,
  onConfirm,
  onReject,
  onReview,
  onNotSold,
  onAddProductLink,
}: {
  mapping: MappingRecord;
  candidates: MappingCandidate[];
  selectedCandidates: number[];
  onToggleCandidate: (id: number) => void;
  workingId: number | null;
  onConfirm: (mapping: MappingRecord, candidate: MappingCandidate, equivalence?: string) => void;
  onReject: (mapping: MappingRecord, candidate: MappingCandidate) => void;
  onReview: (mapping: MappingRecord, action: string, payload: Record<string, unknown>) => Promise<boolean>;
  onNotSold: (mapping: MappingRecord) => void;
  onAddProductLink: (mapping: MappingRecord, url: string) => Promise<boolean>;
}) {
  const [productUrl, setProductUrl] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [equivalence, setEquivalence] = useState("exato");
  const unique = Array.from(new Map([...candidates].reverse().map(c => [c.external_id || c.product_url || c.id, c])).values()).reverse();
  const shown = expanded ? unique : unique.slice(0, 3);
  const manual = mapping.manual_price;
  const capture = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    const form = event.currentTarget;
    const data = new FormData(form);
    const date = new Date(String(data.get("observed_at")));
    if (!Number.isFinite(date.getTime())) return;
    const saved = await onReview(mapping, "preco-manual", {
      product_url: data.get("product_url"), label_photo_url: data.get("label_photo_url"), price: String(data.get("price")).replace(",", "."), observed_at: date.toISOString()
    });
    if (saved) form.reset();
  };
  const isConfirmed = mapping.status === "confirmado";
  const isNotSold = mapping.status === "nao_vendido";
  const isSavingProductLink = workingId === -mapping.id;
  const pompeiaSearch = mapping.evidence?.pompeia_search as {
    source_status?: string;
    source_product_name?: string;
    search_url?: string;
  } | undefined;
  const submitProductLink = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (await onAddProductLink(mapping, productUrl)) setProductUrl("");
  };
  return (
    <article className="mapping-card" tabIndex={0} onKeyDown={event => {
      if (event.target !== event.currentTarget || workingId !== null || isConfirmed || isNotSold) return;
      const key = event.key.toLowerCase();
      if (key === "a" && shown[0] && shown[0].vetoes.length === 0) { event.preventDefault(); void onConfirm(mapping, shown[0], equivalence); }
      if (key === "r" && shown[0]) { event.preventDefault(); void onReject(mapping, shown[0]); }
      if (key === "o" && unique.length > 1) { event.preventDefault(); setExpanded(!expanded); }
      if (key === "s") { event.preventDefault(); onNotSold(mapping); }
      if (key === "p") { event.preventDefault(); (event.currentTarget.nextElementSibling as HTMLElement | null)?.focus(); }
    }}>
      {!isConfirmed && !isNotSold && unique[0] && !unique[0].vetoes.length && <label><input type="checkbox" checked={selectedCandidates.includes(unique[0].id)} onChange={() => onToggleCandidate(unique[0]!.id)} /> Selecionar primeiro candidato para o lote</label>}
      <div className="mapping-product"><span className="erp-code">ERP {mapping.product.erp_code}</span><strong>{mapping.product.description}</strong><span><Store size={13} />{mapping.retailer.name} · {mapping.retailer.unit}</span></div>
      <LlamaCorrelation evidence={mapping.evidence} />
      {pompeiaSearch?.source_status && <div className="candidate-empty"><Search size={14} />Busca na loja: {pompeiaSearch.source_status}{pompeiaSearch.source_product_name ? ` · ${pompeiaSearch.source_product_name}` : ""}{pompeiaSearch.search_url && <a href={pompeiaSearch.search_url} target="_blank" rel="noreferrer">Abrir busca no site ↗</a>}</div>}
      {!isConfirmed && !isNotSold && <div className="mapping-manual-actions">
        <form className="mapping-product-link" onSubmit={submitProductLink}>
          <label htmlFor={`pompeia-product-url-${mapping.id}`}>URL do produto no mercado selecionado</label>
          <div className="mapping-product-link-controls">
            <input id={`pompeia-product-url-${mapping.id}`} required type="url" className="text-input" value={productUrl} onChange={(event) => setProductUrl(event.target.value)} placeholder="https://…" />
            <button className="button button-secondary small-button" type="submit" disabled={isSavingProductLink || !productUrl.trim()}>{isSavingProductLink ? <LoaderCircle className="spin" size={14} /> : <Plus size={14} />}Adicionar URL</button>
          </div>
        </form>
        <button className="button button-quiet small-button mapping-not-sold-button" onClick={() => onNotSold(mapping)} disabled={isSavingProductLink}>{isSavingProductLink ? <LoaderCircle className="spin" size={14} /> : <X size={14} />}Não tem esse produto no site</button>
      </div>}
      {manual && <div className="manual-reading"><strong>Leitura manual · {formatPrice(manual.price)}</strong> {manual.author_name} · {new Date(manual.observed_at).toLocaleString("pt-BR")} · <a href={manual.product_url} target="_blank" rel="noreferrer">Ver produto</a></div>}
      {!isNotSold && <details className="manual-reading">
        <summary>Registrar preço visto no site</summary>
        <form onSubmit={capture}>
          <label>URL do produto<input className="text-input" type="url" name="product_url" placeholder="https://…" /></label>
          <label>URL da foto da etiqueta<input className="text-input" type="url" name="label_photo_url" /></label>
          <label>Preço regular (R$)<input className="text-input" name="price" required inputMode="decimal" pattern="[0-9]+([.,][0-9]{1,2})?" placeholder="0,00" /></label>
          <label>Data e hora local<input className="text-input" type="datetime-local" required name="observed_at" /></label>
          <button className="button button-secondary small-button" disabled={workingId !== null}>Salvar leitura manual</button>
        </form>
        <p>A leitura fica separada dos preços automáticos e não entra na comparação.</p>
      </details>}
      {!isConfirmed && !isNotSold && shown.length > 0 && <label>Equivalência
        <select value={equivalence} onChange={e => setEquivalence(e.target.value)}>
          <option value="exato">Exato</option>
          <option value="equivalente_mesma_marca_outra_embalagem">Mesma marca, outra embalagem</option>
          <option value="equivalente_categoria">Categoria</option>
        </select>
      </label>}
      {isConfirmed ? <div className="candidate-empty"><CheckCircle2 size={14} />Já confirmado na loja: {mapping.catalog_name || mapping.external_id || mapping.external_sku || "produto vinculado"}{mapping.product_url && <a href={mapping.product_url} target="_blank" rel="noreferrer">Abrir página do produto ↗</a>}</div> : isNotSold ? <div className="candidate-empty"><X size={14} />Marcado como não vendido nesta unidade.</div> : shown.length ? shown.map((candidate) => {
        const candidateSearchStatus = typeof candidate.evidence?.source_status === "string" ? candidate.evidence.source_status : null;
        const searchUrl = typeof candidate.evidence?.search_url === "string" ? candidate.evidence.search_url : "";
        const isImportedSearchResult = candidate.evidence?.import_source === "pompeia-search-csv";
        const isManualUrlCandidate = candidate.evidence?.identity_source === "manual_product_url";
        const llmSuggestion = candidate.evidence?.llm_suggestion as { confidence?: number; model?: string } | undefined;
        const llmSuggestionModel = llmSuggestion?.model?.toLowerCase().includes("llama") ? "Llama" : llmSuggestion?.model?.toLowerCase().includes("qwen") ? "Qwen" : "IA";
        const llmSuggestionLabel = llmSuggestion && typeof llmSuggestion.confidence === "number" ? `Sugestão do ${llmSuggestionModel} · revisar (${llmSuggestion.confidence}% confiança)` : `Sugestão do ${llmSuggestionModel} · revisar`;
        return (
        <div className="candidate-row" key={candidate.id}>
          {typeof candidate.evidence?.image_url === "string" && /^https:\/\/(?:phygital-files\.mercafacil\.com|atacadaobr\.vtexassets\.com|www\.confianca\.com\.br|www\.smlider\.com\.br)\//.test(candidate.evidence.image_url) && <span role="img" aria-label={candidate.name} className="review-photo" style={{backgroundImage: `url(${JSON.stringify(candidate.evidence.image_url)})`}} />}
          <div className="candidate-data">{candidate.measure && <span>{candidate.measure}</span>}<span className="candidate-score">{llmSuggestion ? llmSuggestionLabel : isManualUrlCandidate ? "URL informada · confira o produto" : isImportedSearchResult ? `Busca Pompéia: ${candidateSearchStatus || "correspondência"}` : `${Number(candidate.score).toFixed(0)}% similaridade`}</span><strong>{candidate.name}</strong><span>ID {candidate.external_id || "—"}{candidate.external_sku ? ` · SKU ${candidate.external_sku}` : ""}{candidate.brand ? ` · ${candidate.brand}` : ""}</span>{candidate.external_gtin && <span>GTIN {candidate.external_gtin}</span>}{candidate.reasons.map((reason) => <span key={reason}>{reason}</span>)}{candidate.observed_price && <span>Preço visto na busca: {formatPrice(candidate.observed_price)}</span>}{candidate.vetoes.length > 0 && <span className="candidate-veto">Revisar: {candidate.vetoes.join(" · ")}</span>}{candidate.product_url && <a href={candidate.product_url} target="_blank" rel="noreferrer">Abrir página pública <ArrowUpRight size={12} /></a>}{!candidate.product_url && searchUrl && <a href={searchUrl} target="_blank" rel="noreferrer">Abrir busca no site <ArrowUpRight size={12} /></a>}</div>
          <div className="candidate-actions"><button className="button button-primary small-button" onClick={() => onConfirm(mapping, candidate, equivalence)} disabled={workingId === candidate.id || candidate.vetoes.length > 0}>{workingId === candidate.id ? <LoaderCircle className="spin" size={14} /> : <Check size={14} />}Confirmar ID</button><button className="button button-quiet small-button" onClick={() => onReject(mapping, candidate)} disabled={workingId === candidate.id}>Rejeitar</button></div>
        </div>
        );
      }) : <div className="candidate-empty"><Clock3 size={14} />Nenhuma sugestão disponível para revisão.</div>}
      {!isConfirmed && !isNotSold && unique.length > 0 && <div className="review-controls">
        {!expanded && <button className="button button-secondary small-button" disabled={workingId !== null} onClick={() => onReview(mapping, "nenhum-destes", {candidate_ids: shown.map(c => c.id)})}>Nenhum destes</button>}
        {unique.length > 3 && <button className="button button-quiet small-button" onClick={() => setExpanded(!expanded)}>{expanded ? "Ver só os três primeiros" : `Ver todas as ${unique.length} sugestões`}</button>}
      </div>}
    </article>
  );
}

function ListsPage({
  lists,
  loading,
  error,
  selectedListId,
  onSelectList,
  onReload,
  onToast,
  onStartRun,
  invalidate,
}: {
  lists: ProductList[];
  loading: boolean;
  error: unknown;
  selectedListId: number | null;
  onSelectList: (id: number) => void;
  onReload: () => void;
  onToast: (message: string) => void;
  onStartRun: (run: CollectionRun) => void;
  invalidate: () => void;
}) {
  const [newName, setNewName] = useState("");
  const [newDescription, setNewDescription] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [preview, setPreview] = useState<{ preview_token: string; count: number; problems: Array<{ linha: number; motivo: string }>; results: Array<{ erp_code: string; description: string }> } | null>(null);
  const [busy, setBusy] = useState(false);

  const createList = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    setBusy(true);
    try {
      const list = await apiFetch<ProductList>("listas/", { method: "POST", body: JSON.stringify({ name: newName, description: newDescription }) });
      setNewName(""); setNewDescription(""); invalidate(); onSelectList(list.id); onToast("Lista criada.");
    } catch (error) { onToast(errorText(error)); }
    finally { setBusy(false); }
  };

  const previewImport = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault();
    if (!file) return;
    setBusy(true);
    try {
      const data = new FormData(); data.append("file", file);
      const result = await apiFetch<typeof preview>("listas/importar/previa/", { method: "POST", body: data });
      setPreview(result);
      onToast(`${result?.count ?? 0} linhas preparadas para pré-visualização.`);
    } catch (error) { onToast(errorText(error)); }
    finally { setBusy(false); }
  };

  const confirmImport = async () => {
    if (!preview || !selectedListId) return;
    setBusy(true);
    try {
      const result = await apiFetch<{ imported: number; problems: Array<{ linha: number; motivo: string }>; mapping_run: CollectionRun | null }>("listas/importar/confirmar/", {
        method: "POST",
        body: JSON.stringify({ preview_token: preview.preview_token, product_list: selectedListId, rows: preview.results }),
      });
      if (result.mapping_run?.total_jobs) {
        onStartRun(result.mapping_run);
        onToast(`${result.imported} produto(s) importado(s). A identificação e a busca de preços começaram automaticamente.`);
      } else if (result.mapping_run?.totals?.already_queued) {
        onToast(`${result.imported} produto(s) importado(s). A busca automática já está em andamento.`);
      } else {
        onToast(`${result.imported} produto(s) importado(s). Não há novas buscas pendentes.`);
      }
      setPreview(null); setFile(null); invalidate();
    } catch (error) { onToast(errorText(error)); }
    finally { setBusy(false); }
  };

  const archive = async (list: ProductList) => {
    if (!window.confirm(`Arquivar a lista “${list.name}”?`)) return;
    try { await apiFetch(`listas/${list.id}/`, { method: "DELETE" }); onToast("Lista arquivada."); invalidate(); }
    catch (error) { onToast(errorText(error)); }
  };

  return (
    <>
      <PageHeading eyebrow="CATÁLOGO COMPARTILHADO" title="Listas de produtos" description="Crie listas, importe CSV ou XLSX e mantenha uma base mestre compartilhada." />
      <div className="lists-layout">
        <section className="panel lists-panel"><div className="panel-heading"><div><span className="eyebrow">SUAS LISTAS</span><h2>{lists.length} listas ativas</h2></div></div>
          {loading ? <div className="table-loading"><LoaderCircle size={16} className="spin" />Carregando listas…</div> : error ? <div className="query-error-panel"><p className="inline-error">{errorText(error)}</p><button className="button button-secondary small-button" onClick={onReload}>Tentar novamente</button></div> : lists.length ? <div className="lists-table">{lists.map((list) => <div className={`list-row ${selectedListId === list.id ? "selected" : ""}`} key={list.id}>
            <button className="list-row-main" onClick={() => onSelectList(list.id)}><div className="list-icon"><ListChecks size={17} /></div><span><strong>{list.name}</strong><small>{list.description || "Lista compartilhada"}</small></span></button><span className="list-count">{list.item_count} produtos</span><span className="list-date">Atualizada {formatDate(list.last_collection_at)}</span><button className="icon-button" onClick={() => void archive(list)} aria-label={`Arquivar ${list.name}`}><MoreHorizontal size={17} /></button>
          </div>)}</div> : <EmptyState title="Nenhuma lista ativa" copy="Crie uma lista ou importe os 369 produtos comuns para começar." />}
          <div className="panel-footer"><span>Listas compartilhadas entre compradores e administradores</span></div>
        </section>
        <section className="panel create-list-panel"><span className="eyebrow">NOVA LISTA</span><h2>Criar uma lista</h2><form onSubmit={createList}><label className="field-label" htmlFor="list-name">Nome</label><input id="list-name" required className="text-input" value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="Ex.: Mercearia semanal" /><label className="field-label" htmlFor="list-description">Descrição <small>opcional</small></label><textarea id="list-description" className="text-input text-area" value={newDescription} onChange={(event) => setNewDescription(event.target.value)} placeholder="Finalidade ou observações" /><button className="button button-primary full-width" disabled={busy}><Plus size={15} />Criar lista</button></form></section>
      </div>
      <section className="panel import-panel"><div className="panel-heading"><div><span className="eyebrow">IMPORTAR PRODUTOS</span><h2>Adicionar itens por arquivo</h2><p>Colunas reconhecidas: código ERP e descrição do produto. Aceita CSV e XLSX de até 5 MiB.</p></div><div className="import-file-icon"><FileSpreadsheet size={21} /></div></div>
        <form className="import-form" onSubmit={previewImport}><label className="file-drop"><input type="file" accept=".csv,.xlsx" onChange={(event) => setFile(event.target.files?.[0] ?? null)} /><FileSpreadsheet size={18} /><span>{file?.name || "Escolher um arquivo CSV ou XLSX"}</span><small>Prévia antes da importação</small></label><button className="button button-secondary" disabled={!file || busy}>{busy ? <LoaderCircle className="spin" size={15} /> : <Search size={15} />}Pré-visualizar</button></form>
        {preview && <div className="import-preview"><div className="preview-summary"><CheckCircle2 size={17} /><strong>{preview.count} linhas prontas</strong><span>{preview.problems.length} problemas encontrados</span><button className="button button-primary small-button" disabled={busy || !selectedListId || preview.results.length === 0} onClick={() => void confirmImport()}>{busy ? "Importando…" : "Confirmar importação"}</button><button className="icon-button" onClick={() => setPreview(null)} aria-label="Cancelar prévia"><X size={15} /></button></div><div className="preview-rows">{preview.results.slice(0, 8).map((row) => <div key={row.erp_code}><span>{row.erp_code}</span><strong>{row.description}</strong></div>)}</div>{preview.problems.length > 0 && <div className="preview-problems">{preview.problems.slice(0, 5).map((problem) => <span key={`${problem.linha}-${problem.motivo}`}>Linha {problem.linha}: {problem.motivo}</span>)}</div>}</div>}
      </section>
    </>
  );
}

function MarketsPage({ markets, loading, error, onReload }: { markets: Retailer[]; loading: boolean; error: unknown; onReload: () => void }) {
  return (
    <>
      <PageHeading eyebrow="CONECTORES E PRAÇAS" title="Mercados monitorados" description="Cada unidade tem contexto, estado e IDs próprios. Conectores ainda em validação não fornecem preço." />
      {error ? <div className="panel query-error-panel"><p className="inline-error">{errorText(error)}</p><button className="button button-secondary small-button" onClick={onReload}>Tentar novamente</button></div> : null}
      <div className="market-summary-strip"><div><Store size={17} /><span><strong>{markets.length}</strong> unidades cadastradas</span></div><div><BadgeCheck size={17} /><span><strong>{markets.filter((market) => market.verified).length}</strong> conectores liberados</span></div><div><Clock3 size={17} /><span><strong>{markets.filter((market) => !market.verified).length}</strong> em validação</span></div></div>
      {loading ? <div className="panel table-loading"><LoaderCircle size={17} className="spin" />Carregando mercados…</div> : !error && markets.length ? <div className="markets-grid">{markets.map((market) => (
        <article className="panel market-card" key={market.id}><div className="market-card-top"><div className={`market-icon large ${market.is_reference ? "reference" : ""}`}><Store size={19} /></div><span className={`connection-pill ${market.verified ? "connected" : "checking"}`}><i />{market.verified ? "Liberado" : "Em validação"}</span></div><span className="eyebrow">{market.network}</span><h2>{market.name}</h2><p>{market.unit}</p><div className="market-card-details"><span>Praça</span><strong>{market.unit}</strong><span>Conector</span><strong>{market.verified ? "Busca e preço habilitados" : "Aguardando validação pública"}</strong><span>Última validação</span><strong>{formatDate(market.checked_at)}</strong></div>{market.is_reference && <div className="reference-label"><BadgeCheck size={14} />Mercado de referência</div>}{!market.verified && <div className="market-validation-note">Nenhum preço será exibido até validar a resposta pública e a chave direta do produto.</div>}</article>
      ))}</div> : !error ? <EmptyState title="Nenhum mercado cadastrado" copy="Os mercados disponíveis aparecerão aqui quando forem cadastrados." /> : null}
    </>
  );
}

function ConnectorActions({ health, reload, toast }: {
  health: Array<Record<string, unknown>>; reload: () => void; toast: (value: string) => void;
}) {
  const [busy, setBusy] = useState("");
  const verify = async (slug: string) => {
    setBusy(slug);
    try {
      const result = await apiFetch<{ verified: boolean; verified_reason: string }>(
        "saude/mercados/", { method: "POST", body: JSON.stringify({ mercado: slug }) }
      );
      toast(result.verified ? "Conector validado." : result.verified_reason);
      reload();
    } catch (error) { toast(errorText(error)); }
    finally { setBusy(""); }
  };
  return <details className="panel">
    <summary>Verificar conectores</summary>
    {health.map((entry) => {
      const market = entry.retailer as Retailer | undefined;
      const connector = entry.connector as Record<string, unknown> | undefined;
      if (!market) return null;
      return <div className="lineitem" key={market.id}>
        <span>{market.name}<small>{String(connector?.mode || "")} · {String(connector?.last_error || connector?.verified_reason || "")}</small>
          {connector?.source_freshness ? <small>Catálogo {formatDate(String(connector.source_freshness))}</small> : null}</span>
        <button className="button button-secondary small-button" disabled={!!busy} onClick={() => void verify(market.slug)}>Verificar</button>
      </div>;
    })}
  </details>;
}

function AdminPage({ account, health, loading, healthError, onReloadHealth, reloadKey, onReload, onToast }: { account: Account; health: Array<Record<string, unknown>>; loading: boolean; healthError: unknown; onReloadHealth: () => void; reloadKey: number; onReload: () => void; onToast: (value: string) => void }) {
  const [users, setUsers] = useState<Account[]>([]);
  const [logs, setLogs] = useState<Array<Record<string, unknown>>>([]);
  const [usersError, setUsersError] = useState<unknown>(null);
  const [logsError, setLogsError] = useState<unknown>(null);
  const [loadedAdminKey, setLoadedAdminKey] = useState(-1);
  const loadingAdminData = loadedAdminKey !== reloadKey;
  const [busy, setBusy] = useState(false);
  const [newEmail, setNewEmail] = useState("");
  const [newName, setNewName] = useState("");
  const [newRole, setNewRole] = useState<Role>("comprador");
  const [newPassword, setNewPassword] = useState("");

  useEffect(() => {
    let cancelled = false;
    Promise.allSettled([
      apiFetch<Page<Account> | Account[]>("usuarios/?limit=50"),
      apiFetch<Page<Record<string, unknown>> | Record<string, unknown>[]>("auditoria/?limit=20"),
    ]).then(([userResult, auditResult]) => {
      if (cancelled) return;
      if (userResult.status === "fulfilled") {
        setUsers(pageResults(userResult.value));
        setUsersError(null);
      } else setUsersError(userResult.reason);
      if (auditResult.status === "fulfilled") {
        setLogs(pageResults(auditResult.value));
        setLogsError(null);
      } else setLogsError(auditResult.reason);
    }).finally(() => {
      if (!cancelled) setLoadedAdminKey(reloadKey);
    });
    return () => { cancelled = true; };
  }, [reloadKey]);

  const createUser = async (event: FormEvent<HTMLFormElement>) => {
    event.preventDefault(); setBusy(true);
    try {
      const user = await apiFetch<Account>("usuarios/", { method: "POST", body: JSON.stringify({ email: newEmail, display_name: newName, role: newRole, password: newPassword, is_active: true }) });
      setUsers((current) => [user, ...current]); setNewEmail(""); setNewName(""); setNewPassword(""); onToast("Usuário criado.");
    } catch (error) { onToast(errorText(error)); }
    finally { setBusy(false); }
  };

  const resetPassword = async (user: Account) => {
    const password = window.prompt(`Nova senha de pelo menos 12 caracteres para ${user.email}:`);
    if (!password) return;
    try { await apiFetch(`usuarios/${user.id}/redefinir-senha/`, { method: "POST", body: JSON.stringify({ password }) }); onToast("Senha redefinida."); }
    catch (error) { onToast(errorText(error)); }
  };

  const deactivate = async (user: Account) => {
    if (!window.confirm(`Desativar a conta de ${user.display_name}?`)) return;
    try {
      await apiFetch(`usuarios/${user.id}/`, { method: "DELETE" });
      setUsers((current) => current.map((item) => item.id === user.id ? { ...item, is_active: false } : item));
      onToast("Conta desativada.");
    } catch (error) { onToast(errorText(error)); }
  };

  return (
    <>
      <PageHeading eyebrow="CONTROLE DE ACESSO" title="Administração" description="Saúde das coletas, usuários da equipe e histórico de alterações." />
      <ConnectorActions health={health} reload={onReloadHealth} toast={onToast} />
      <section className="panel admin-health-panel"><div className="panel-heading"><div><span className="eyebrow">SAÚDE DOS CONECTORES</span><h2>Cobertura da lista · vínculos confirmados</h2></div><button className="icon-button" aria-label="Atualizar saúde dos conectores" onClick={onReloadHealth}><Activity size={17} /></button></div>{healthError ? <div className="query-error-panel"><p className="inline-error">{errorText(healthError)}</p><button className="button button-secondary small-button" onClick={onReloadHealth}>Tentar novamente</button></div> : loading ? <div className="table-loading">Carregando saúde…</div> : health.length ? <div className="health-table"><div className="health-head"><span>Mercado</span><span>Estado</span><span>IDs confirmados</span><span>Preços recentes</span><span>Cobertura</span></div>{health.map((item, index) => {
        const market = item.retailer as Retailer | undefined;
        const waiting = market?.slug === "tauste-marilia" && !!item.last_error;
        return <div className="health-row" key={market?.slug || index}><strong>{market?.name || "Mercado"}<small style={{display:"block",fontWeight:400}}>Último preço {item.last_success_at ? new Date(String(item.last_success_at)).toLocaleString("pt-BR") : "—"} · {String(item.failures_24h ?? 0)} falhas em 24h · Fila {Array.isArray(item.queue) ? (item.queue as Array<{status:string;count:number;oldest:string}>).map(q => `${q.status} ${q.count} (desde ${new Date(q.oldest).toLocaleString("pt-BR")})`).join(" · ") : "—"}</small></strong><span title={String(item.last_error || "")} className={`connection-pill ${item.verified && !item.paused && !waiting ? "connected" : "checking"}`}><i />{waiting ? "Sem catálogo" : item.paused ? "Pausado" : item.verified ? "Liberado" : "Em validação"}</span><span>{String(item.confirmed_mappings ?? 0)}</span><span>{String(item.fresh_prices ?? 0)}</span><strong>{Number(item.list_total)?Math.round(Number(item.fresh_prices)*100/Number(item.list_total)):0}% · {String(item.coverage_percent ?? 0)}%</strong></div>;
      })}</div> : <div className="empty-inline">Saúde detalhada disponível para perfis administrativos. Mercado sem conector validado não faz coleta.</div>}</section>
      <div className="admin-two-col">
        <section className="panel user-admin-panel"><div className="panel-heading"><div><span className="eyebrow">EQUIPE</span><h2>Usuários e permissões</h2></div><button className="icon-button" aria-label="Atualizar usuários e histórico" onClick={onReload}><Users size={17} /></button></div>{account.role === "programador" && <form className="user-create-form" onSubmit={createUser}><input className="text-input" type="text" required value={newName} onChange={(event) => setNewName(event.target.value)} placeholder="Nome completo" /><input className="text-input" type="email" required value={newEmail} onChange={(event) => setNewEmail(event.target.value)} placeholder="E-mail" /><select className="text-input" value={newRole} onChange={(event) => setNewRole(event.target.value as Role)}><option value="comprador">Comprador</option><option value="administrador">Administrador</option><option value="programador">Programador</option></select><input className="text-input" type="password" minLength={12} required value={newPassword} onChange={(event) => setNewPassword(event.target.value)} placeholder="Senha · 12 caracteres" /><button className="button button-primary" disabled={busy}><Plus size={15} />Criar conta</button></form>}
          {loadingAdminData ? <div className="table-loading"><LoaderCircle size={16} className="spin" />Carregando usuários…</div> : usersError ? <div className="query-error-panel"><p className="inline-error">{errorText(usersError)}</p><button className="button button-secondary small-button" onClick={onReload}>Tentar novamente</button></div> : <div className="user-list">{users.map((user) => <div className="user-list-row" key={user.id}><div className="user-avatar">{user.display_name.slice(0, 1).toUpperCase()}</div><span><strong>{user.display_name}</strong><small>{user.email}</small></span><span className="role-pill">{roleLabel(user.role)}</span><span className={`user-state ${user.is_active ? "active" : "inactive"}`}>{user.is_active ? "Ativo" : "Desativado"}</span><button className="icon-button" aria-label="Redefinir senha" onClick={() => void resetPassword(user)}><Settings2 size={15} /></button>{user.id !== account.id && user.is_active && <button className="icon-button danger-icon" aria-label="Desativar usuário" onClick={() => void deactivate(user)}><X size={15} /></button>}</div>)}</div>}
        </section>
        <section className="panel audit-panel"><div className="panel-heading"><div><span className="eyebrow">RASTREABILIDADE</span><h2>Atividade recente</h2></div><Clock3 size={17} /></div>{loadingAdminData ? <div className="table-loading"><LoaderCircle size={16} className="spin" />Carregando histórico…</div> : logsError ? <div className="query-error-panel"><p className="inline-error">{errorText(logsError)}</p><button className="button button-secondary small-button" onClick={onReload}>Tentar novamente</button></div> : <div className="audit-list">{logs.length ? logs.slice(0, 12).map((log, index) => <div className="audit-row" key={String(log.id ?? index)}><div className="audit-icon"><Activity size={14} /></div><div><strong>{String(log.action || "Alteração registrada")}</strong><span>{String(log.user_name || "Sistema")} · {String(log.entity || "")}</span></div><time>{formatDate(String(log.created_at || ""))}</time></div>) : <div className="empty-inline">As alterações de listas e mapeamentos aparecem aqui.</div>}</div>}</section>
      </div>
    </>
  );
}

function EmptyState({ title, copy, action }: { title: string; copy: string; action?: ReactNode }) {
  return <div className="empty-state"><div className="empty-icon"><CircleHelp size={20} /></div><h3>{title}</h3><p>{copy}</p>{action}</div>;
}

