import { useEffect, useMemo, useRef, useState } from "react";
import { BrowserRouter, NavLink, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import * as XLSX from "xlsx";
import {
  openGoogleProfile,
  scrapeProductsStream,
  startAmazonScrape,
  startMyntraScrape,
  startTatacliqScrape,
  fetchScraperStatus,
  getIndexFileUrl,
  uploadIndexFile
} from "./api";

// ─── AJIO removed from platform order ───────────────────────────────────────
const PLATFORM_ORDER = ["amazon", "myntra", "tatacliq"];
const DASHBOARD_HISTORY_KEY = "columbia-search-history";
const WORKFLOW_STEPS = [
  "Uploading Images",
  "Preparing Search",
  "Marketplace Analysis",
  "FashionCLIP Matching",
  "Similarity Ranking",
  "Validation",
  "Finalizing Results"
];

function readSearchHistory() {
  try {
    return JSON.parse(window.localStorage.getItem(DASHBOARD_HISTORY_KEY) || "[]");
  } catch (err) {
    return [];
  }
}

function writeSearchHistory(entry) {
  const next = [entry, ...readSearchHistory()].slice(0, 12);
  window.localStorage.setItem(DASHBOARD_HISTORY_KEY, JSON.stringify(next));
}

function buildHistoryEntry(results, imageCount, googleLens) {
  const clipMatches = results.reduce((sum, group) => sum + Object.keys(group.columbia_matches || {}).length, 0);
  const marketplaceMatches = results.reduce(
    (sum, group) => sum + (group.listings || []).filter((item) => item?.url).length,
    0
  );
  const validated = results.filter((group) => group.status !== "flagged").length;
  const timestamp = new Date().toISOString();

  return {
    id: timestamp,
    title: `${imageCount} image search`,
    images: imageCount,
    results: results.length,
    clipMatches,
    marketplaceMatches,
    validated,
    googleLens,
    timestamp
  };
}

function AppShell({ children }) {
  const [darkMode, setDarkMode] = useState(true);
  const location = useLocation();

  useEffect(() => {
    document.documentElement.classList.toggle("dark", darkMode);
  }, [darkMode]);

  return (
    <div className="app-shell min-h-screen bg-app text-slate-950 transition-colors duration-500 dark:text-white">
      <div className="ambient-grid" />
      <nav className="sticky top-0 z-40 border-b border-slate-950/10 bg-white/75 backdrop-blur-2xl dark:border-white/10 dark:bg-[#070a12]/75">
        <div className="mx-auto flex h-16 max-w-[1600px] items-center justify-between gap-4 px-4 sm:px-6 xl:px-8">
          <NavLink to="/" className="flex min-w-0 items-center gap-3">
            <span className="grid h-10 w-10 shrink-0 place-items-center rounded-2xl border border-slate-950/10 bg-slate-950 text-white shadow-soft dark:border-white/10 dark:bg-white dark:text-slate-950">
              <span className="logo-mark" />
            </span>
            <span className="min-w-0">
              <span className="block truncate text-sm font-semibold tracking-tight">Columbia Visual Intelligence</span>
              <span className="block text-[10px] uppercase tracking-[0.28em] text-slate-500 dark:text-white/45">AI Search OS</span>
            </span>
          </NavLink>

          <div className="hidden items-center rounded-full border border-slate-950/10 bg-slate-950/[0.03] p-1 text-sm font-medium text-slate-600 dark:border-white/10 dark:bg-white/[0.04] dark:text-white/60 lg:flex">
            <NavItem to="/">Dashboard</NavItem>
            <NavItem to="/accurate-search">Accurate Search</NavItem>
            <span className="rounded-full px-4 py-2 text-slate-400 dark:text-white/35">Analytics</span>
            <NavItem to="/improve">Improve Dataset</NavItem>
          </div>

          <div className="flex items-center gap-2">
            <button
              type="button"
              onClick={() => setDarkMode((prev) => !prev)}
              className="icon-button"
              aria-label="Toggle theme"
              title="Toggle theme"
            >
              {darkMode ? "☾" : "☼"}
            </button>
            <button type="button" className="icon-button" aria-label="Settings" title="Settings">
              ⚙
            </button>
            <button type="button" className="profile-button" aria-label="Profile menu" title="Profile menu">
              CV
            </button>
          </div>
        </div>
      </nav>
      <main key={location.pathname} className="page-transition">
        {children}
      </main>
    </div>
  );
}

function NavItem({ to, children }) {
  return (
    <NavLink
      to={to}
      className={({ isActive }) =>
        `rounded-full px-4 py-2 transition ${
          isActive
            ? "bg-cyan-300 text-slate-950 shadow-sm"
            : "hover:bg-white/70 hover:text-slate-950 dark:hover:bg-white/10 dark:hover:text-white"
        }`
      }
    >
      {children}
    </NavLink>
  );
}

function DashboardPage() {
  const navigate = useNavigate();
  const [history, setHistory] = useState([]);
  const [platformStatus, setPlatformStatus] = useState({});

  useEffect(() => {
    let active = true;
    const loadLiveData = async () => {
      setHistory(readSearchHistory());
      try {
        const response = await fetchScraperStatus(40);
        if (active) {
          setPlatformStatus(response?.platforms || {});
        }
      } catch (err) {
        if (active) {
          setPlatformStatus({});
        }
      }
    };
    loadLiveData();
    const timer = window.setInterval(loadLiveData, 5000);
    return () => {
      active = false;
      window.clearInterval(timer);
    };
  }, []);

  const dashboardStats = useMemo(() => {
    const totalSearches = history.length;
    const totalMatches = history.reduce((sum, item) => sum + (item.clipMatches || 0) + (item.marketplaceMatches || 0), 0);
    const totalImages = history.reduce((sum, item) => sum + (item.images || 0), 0);
    const validationTotal = history.reduce((sum, item) => sum + (item.results || 0), 0);
    const validationPassed = history.reduce((sum, item) => sum + (item.validated || 0), 0);
    const validationAccuracy = validationTotal ? `${Math.round((validationPassed / validationTotal) * 100)}%` : "N/A";

    return [
      ["Total Searches", String(totalSearches), "local runs"],
      ["Total Matches", String(totalMatches), "CLIP + marketplace"],
      ["Validation Accuracy", validationAccuracy, validationTotal ? "live result history" : "no runs yet"],
      ["Recent Uploads", String(totalImages), "from completed searches"]
    ];
  }, [history]);

  const livePlatforms = ["amazon", "myntra", "tatacliq"].map((platform) => ({
    platform,
    ...(platformStatus[platform] || {})
  }));
  const activeIndexers = livePlatforms.filter((item) => item.indexer_active).length;
  const activeScrapers = livePlatforms.filter((item) => item.scraper_running).length;
  const indexedTotal = livePlatforms.reduce((sum, item) => sum + (item.indexed_count || 0), 0);
  const productsTotal = livePlatforms.reduce((sum, item) => sum + (item.products_count || 0), 0);
  const liveSignals = [
    ["FashionCLIP vector match", history.length ? `${history[0].clipMatches} latest` : "Ready"],
    ["Marketplace candidates", history.length ? `${history[0].marketplaceMatches} latest` : "Waiting"],
    ["Dataset indexed", productsTotal ? `${indexedTotal}/${productsTotal}` : "Loading"],
    ["Live scrapers", `${activeScrapers} running`]
  ];

  return (
    <section className="mx-auto max-w-[1600px] px-4 py-8 sm:px-6 xl:px-8">
      <div className="dashboard-hero relative overflow-hidden rounded-[2rem] border border-slate-950/10 bg-white/80 p-6 shadow-soft dark:border-white/10 dark:bg-white/[0.045] sm:p-10 xl:p-14">
        <div className="hero-orbit" />
          <div className="relative z-10 grid min-h-[400px] items-center gap-8 lg:grid-cols-[1fr_0.78fr]">
          <div className="max-w-4xl">
            <p className="mb-5 text-xs font-semibold uppercase tracking-[0.34em] text-cyan-600 dark:text-cyan-300">
              Visual commerce intelligence
            </p>
            <h1 className="max-w-5xl text-5xl font-semibold leading-[0.95] tracking-tight sm:text-6xl xl:text-7xl">
              Marketplace lookups from a{" "}
              <span className="gradient-text">single photo</span>
            </h1>
            <p className="mt-7 max-w-2xl text-base leading-8 text-slate-600 dark:text-white/62 sm:text-lg">
              Compare product photos across marketplace listings, CLIP similarity, and Columbia validation with a focused AI search workspace.
            </p>
            <button
              type="button"
              onClick={() => navigate("/accurate-search")}
              className="primary-button mt-9"
            >
              Start Search
            </button>
          </div>
          <div className="hero-panel">
            <div className="flex items-center justify-between">
              <span className="text-xs uppercase tracking-[0.3em] text-slate-500 dark:text-white/45">Live intelligence</span>
              <span className="status-pill bg-emerald-500/12 text-emerald-500">CLIP Online</span>
            </div>
            <div className="mt-8 space-y-4">
              {liveSignals.map(([label, value], index) => (
                <div key={label} className="mini-signal" style={{ animationDelay: `${index * 90}ms` }}>
                  <span className="signal-dot" />
                  <span>{label}</span>
                  <span className="ml-auto text-slate-400 dark:text-white/35">{value}</span>
                </div>
              ))}
            </div>
          </div>
        </div>
      </div>

      <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
        {dashboardStats.map(([label, value, meta]) => (
          <MetricCard key={label} label={label} value={value} meta={meta} />
        ))}
      </div>

      <div className="mt-6 grid gap-6 xl:grid-cols-[1fr_0.75fr]">
        <section className="panel p-5 sm:p-6">
          <div className="flex items-center justify-between gap-4">
            <h2 className="text-lg font-semibold">Recent Activity</h2>
            <span className="status-pill">Updated now</span>
          </div>
          <div className="mt-5 divide-y divide-slate-950/8 dark:divide-white/8">
            {history.length ? history.slice(0, 5).map((item) => (
              <div key={item.id} className="grid gap-3 py-4 sm:grid-cols-[1fr_auto_auto] sm:items-center">
                <div>
                  <p className="font-medium">{item.title}</p>
                  <p className="text-sm text-slate-500 dark:text-white/45">
                    {item.clipMatches} CLIP matches · {item.marketplaceMatches} marketplace listings · {item.googleLens ? "Google Lens on" : "Google Lens off"}
                  </p>
                </div>
                <span className="text-sm text-slate-500 dark:text-white/45">{item.images} images</span>
                <span className="h-2 w-24 overflow-hidden rounded-full bg-slate-950/10 dark:bg-white/10">
                  <span className="block h-full rounded-full bg-cyan-500" style={{ width: `${Math.max(8, item.results ? (item.validated / item.results) * 100 : 0)}%` }} />
                </span>
              </div>
            )) : (
              <div className="py-10 text-sm text-slate-500 dark:text-white/45">
                Completed searches will appear here automatically after the workflow finishes.
              </div>
            )}
          </div>
        </section>
        <section className="panel p-5 sm:p-6">
          <h2 className="text-lg font-semibold">Search Health</h2>
          <div className="mt-6 grid grid-cols-2 gap-4">
            <AnalyticsTile label="Indexed" value={`${indexedTotal}/${productsTotal}`} />
            <AnalyticsTile label="Indexers active" value={String(activeIndexers)} />
            <AnalyticsTile label="Scrapers active" value={String(activeScrapers)} />
            <AnalyticsTile label="Platforms" value="3 live" />
          </div>
        </section>
      </div>
    </section>
  );
}

// ─── ACCURATE SEARCH WORKSPACE ───────────────────────────────────────────────

function AccurateSearchWorkspace() {
  const [files, setFiles] = useState([]);
  const [previews, setPreviews] = useState([]);
  const [results, setResults] = useState([]);
  const [progressByImage, setProgressByImage] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [useGoogleLens, setUseGoogleLens] = useState(false);
  const [showGoogleProgress, setShowGoogleProgress] = useState(false);
  const [profileStatus, setProfileStatus] = useState("");
  // No tab state needed — results always render grouped by image
  const [modalOpen, setModalOpen] = useState(false);
  const [doneCount, setDoneCount] = useState(0);
  const resultsRef = useRef(null);
  const pendingResultsRef = useRef([]);

  useEffect(() => {
    if (!files.length) {
      setPreviews([]);
      return;
    }
    const nextPreviews = files.map((item) => ({
      name: item.name,
      url: URL.createObjectURL(item)
    }));
    setPreviews(nextPreviews);
    return () => nextPreviews.forEach((item) => URL.revokeObjectURL(item.url));
  }, [files]);

  const previewLookup = useMemo(
    () =>
      previews.reduce((acc, item) => {
        acc[item.name] = item.url;
        return acc;
      }, {}),
    [previews]
  );

  // ─── kept for sidebar metrics only ──────────────────────────────────────
  const totalClipMatches = useMemo(() => {
    return results.reduce((sum, group) => sum + Object.keys(group.columbia_matches || {}).length, 0);
  }, [results]);

  const progressPercent = files.length ? Math.min(100, Math.round((doneCount / files.length) * 100)) : 0;
  const activeStep = Math.min(WORKFLOW_STEPS.length - 1, Math.floor((progressPercent / 100) * WORKFLOW_STEPS.length));

  const handleFiles = (selectedFiles) => {
    setError("");
    setResults([]);
    setDoneCount(0);
    setProgressByImage({});
    if (!selectedFiles.length) {
      setFiles([]);
      return;
    }
    setFiles(selectedFiles);
  };

  const handleSearch = async () => {
    if (!files.length) {
      setError("Please add at least one product image before starting.");
      return;
    }

    setLoading(true);
    setModalOpen(true);
    setError("");
    setResults([]);
    pendingResultsRef.current = [];
    setDoneCount(0);
    setProgressByImage(
      files.reduce((acc, file) => {
        acc[file.name] = "Queued";
        return acc;
      }, {})
    );

    try {
      await scrapeProductsStream(
        files,
        {
          showProcess: useGoogleLens && showGoogleProgress,
          disableGoogle: !useGoogleLens
        },
        {
          onResult: (item) => {
            pendingResultsRef.current = [
              ...pendingResultsRef.current.filter((entry) => entry.image !== item.image),
              item
            ];
            setProgressByImage((prev) => ({
              ...prev,
              [item.image]: "Complete"
            }));
            setDoneCount((prev) => Math.min(files.length, prev + 1));
          },
          onError: (payload) => {
            const message = payload?.error || "Scrape failed.";
            setError(message);
            if (payload?.image) {
              setProgressByImage((prev) => ({
                ...prev,
                [payload.image]: "Failed"
              }));
            }
          },
          onDone: () => {
            const finalResults = pendingResultsRef.current;
            setResults(finalResults);
            setLoading(false);
            setDoneCount(files.length);
            writeSearchHistory(buildHistoryEntry(finalResults, files.length, useGoogleLens));
            window.setTimeout(() => {
              setModalOpen(false);
              resultsRef.current?.scrollIntoView({ behavior: "smooth", block: "start" });
            }, 850);
          }
        }
      );
    } catch (err) {
      setError(err.message || "Scrape failed.");
      setLoading(false);
      pendingResultsRef.current = [];
      window.setTimeout(() => setModalOpen(false), 600);
    }
  };

  const handleExport = () => {
    const rows = [];
    results.forEach((group) => {
      const byPlatform = (group.listings || []).reduce((acc, item) => {
        acc[item.platform] = item;
        return acc;
      }, {});

      PLATFORM_ORDER.forEach((platform) => {
        const entry = byPlatform[platform];
        rows.push({
          Image: group.image,
          Source: "marketplace_google_lens",
          Platform: platform,
          ProductName: entry?.product_name || "Not Found",
          Price: entry?.price || "Not Found",
          Url: entry?.url || "",
          SimilarityScore: entry?.similarity_score ?? "",
          Confidence: getConfidence(entry?.similarity_score),
          ValidationStatus: group.status || "",
          PriceFlag: Boolean(entry?.price_flag),
          SimilarityFlag: Boolean(entry?.similarity_flag)
        });
      });

      const columbiaMatches = group.columbia_matches || {};
      PLATFORM_ORDER.forEach((platform) => {
        const match = columbiaMatches[platform];
        if (!match) return;
        rows.push({
          Image: group.image,
          Source: "fashionclip_columbia_data",
          Platform: platform,
          ProductName: match.name || "",
          Price: match.price || "",
          Url: match.url || "",
          SimilarityScore: match.score ?? "",
          Confidence: getConfidence(match.score),
          ValidationStatus: group.status || "",
          PriceFlag: "",
          SimilarityFlag: ""
        });
      });
    });

    const worksheet = XLSX.utils.json_to_sheet(rows);
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, "Results");
    XLSX.writeFile(workbook, "columbia-visual-search-results.xlsx");
  };

  const handleOpenProfile = async () => {
    setProfileStatus("Opening...");
    try {
      const response = await openGoogleProfile();
      setProfileStatus(response?.status === "already_open" ? "Profile already open" : "Chrome opened for login");
    } catch (err) {
      setProfileStatus("Failed to open profile");
    }
  };

  return (
    <section className="mx-auto max-w-[1600px] px-4 py-6 sm:px-6 xl:px-8">
      <div className="mb-5 flex flex-col justify-between gap-4 lg:flex-row lg:items-end">
        <div>
          <p className="text-xs font-semibold uppercase tracking-[0.32em] text-cyan-600 dark:text-cyan-300">Accurate Search Workspace</p>
          <h1 className="mt-3 text-3xl font-semibold tracking-tight sm:text-5xl">Run bulk product intelligence</h1>
        </div>
        <div className="flex flex-wrap items-center gap-3">
          <button type="button" onClick={handleOpenProfile} className="secondary-button">Load Google Profile</button>
          <button type="button" onClick={handleExport} disabled={!results.length} className="secondary-button disabled:opacity-45">
            Export to Excel
          </button>
        </div>
      </div>

      <div className="workspace-grid">
        <section className="space-y-5">
          <div className="panel p-5 sm:p-6">
            <div className="flex flex-wrap items-start justify-between gap-4">
              <div>
                <h2 className="text-xl font-semibold">Upload queue</h2>
                <p className="mt-1 text-sm text-slate-500 dark:text-white/48">Drop product photos here. FashionCLIP matching runs by default.</p>
              </div>
              <span className="status-pill bg-cyan-500/12 text-cyan-600 dark:text-cyan-300">{files.length} images</span>
            </div>

            <label
              className={`upload-zone mt-5 ${isDragging ? "is-dragging" : ""}`}
              onDragOver={(event) => { event.preventDefault(); setIsDragging(true); }}
              onDragLeave={() => setIsDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setIsDragging(false);
                handleFiles(event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : []);
              }}
            >
              <input type="file" accept="image/*" multiple className="hidden" onChange={(event) => handleFiles(event.target.files ? Array.from(event.target.files) : [])} />
              <span className="upload-glyph">↑</span>
              <span className="font-semibold">{previews.length ? "Replace or add a new batch" : "Drop images or click to upload"}</span>
              <span className="text-sm text-slate-500 dark:text-white/45">Bulk image search, validation, and export-ready results</span>
            </label>

            {previews.length > 0 && (
              <div className="mt-5 grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
                {previews.map((item, index) => (
                  <div key={item.url} className="queue-card">
                    <img src={item.url} alt={item.name} className="h-24 w-24 rounded-2xl object-cover" />
                    <div className="min-w-0">
                      <p className="truncate text-sm font-semibold">{item.name}</p>
                      <p className="mt-1 text-xs text-slate-500 dark:text-white/45">
                        {progressByImage[item.name] || (loading ? "Queued" : `Image ${index + 1}`)}
                      </p>
                    </div>
                  </div>
                ))}
              </div>
            )}
          </div>

          <div className="panel p-5 sm:p-6">
            <div className="flex flex-col gap-5 xl:flex-row xl:items-center xl:justify-between">
              <div>
                <h2 className="text-xl font-semibold">Search controls</h2>
                <p className="mt-1 text-sm text-slate-500 dark:text-white/48">CLIP accurate matching is always enabled. Google Lens is optional.</p>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <button
                  type="button"
                  onClick={() => {
                    setUseGoogleLens((prev) => {
                      const next = !prev;
                      setShowGoogleProgress(next);
                      return next;
                    });
                  }}
                  className={`lens-toggle ${useGoogleLens ? "is-on" : ""}`}
                  title="Uses external Google image matching"
                  aria-pressed={useGoogleLens}
                >
                  <span className="toggle-track"><span className="toggle-knob" /></span>
                  <span>
                    <span className="block text-sm font-semibold">Use Google Lens</span>
                    <span className="block text-xs opacity-60">Uses external Google image matching</span>
                  </span>
                </button>
                {useGoogleLens && (
                  <button
                    type="button"
                    onClick={() => setShowGoogleProgress((prev) => !prev)}
                    className={`lens-toggle compact ${showGoogleProgress ? "is-on" : ""}`}
                    title="Opens the existing Google browser progress window while Lens runs"
                    aria-pressed={showGoogleProgress}
                  >
                    <span className="toggle-track"><span className="toggle-knob" /></span>
                    <span>
                      <span className="block text-sm font-semibold">Show Google Progress</span>
                      <span className="block text-xs opacity-60">Opens browser progress during Lens</span>
                    </span>
                  </button>
                )}
                <button type="button" onClick={handleSearch} disabled={loading} className="primary-button disabled:cursor-not-allowed disabled:opacity-60">
                  {loading ? "Searching..." : "Start Marketplace Scrape"}
                </button>
              </div>
            </div>
            {profileStatus && <p className="mt-4 text-xs text-slate-500 dark:text-white/45">{profileStatus}</p>}
            {error && <p className="mt-4 rounded-2xl border border-red-500/20 bg-red-500/10 px-4 py-3 text-sm text-red-500">{error}</p>}
          </div>
        </section>

        <aside className="space-y-5 xl:sticky xl:top-24 xl:self-start">
          <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-1">
            <MetricCard label="Queued Images" value={String(files.length)} meta={loading ? "Processing" : "Ready"} />
            <MetricCard label="CLIP Matches" value={String(totalClipMatches)} meta="Primary intelligence" />
            <MetricCard label="Google Lens" value={useGoogleLens ? "On" : "Off"} meta="External matching" />
            <MetricCard label="Validation" value={`${results.filter((item) => item.status !== "flagged").length}/${results.length || 0}`} meta="Accepted groups" />
          </div>
          <div className="panel p-5">
            <h3 className="font-semibold">AI insights</h3>
            <div className="mt-4 space-y-3 text-sm text-slate-500 dark:text-white/48">
              <p>FashionCLIP is prioritized for similarity ranking and Columbia data validation.</p>
              <p>{useGoogleLens ? `External marketplace discovery will run${showGoogleProgress ? " with visible Google progress." : " headlessly."}` : "Google Lens is disabled, so the run stays focused on CLIP validation."}</p>
            </div>
          </div>

            
        </aside>
      </div>

      {/* ─── RESULTS SECTION — always grouped by image, no tabs ─────────── */}
      <section ref={resultsRef} className="mt-6 panel p-5 sm:p-6">
        <div className="flex flex-col justify-between gap-4 lg:flex-row lg:items-center">
          <div>
            <h2 className="text-2xl font-semibold">Results</h2>
            <p className="mt-1 text-sm text-slate-500 dark:text-white/48">
              Each uploaded image has its own result block with marketplace matches.
            </p>
          </div>
          {results.length > 0 && (
            <span className="status-pill bg-cyan-500/12 text-cyan-600 dark:text-cyan-300">
              {results.length} image{results.length !== 1 ? "s" : ""} analysed
            </span>
          )}
        </div>

        {!results.length ? (
          <div className="mt-6 grid min-h-56 place-items-center rounded-3xl border border-dashed border-slate-950/15 bg-slate-950/[0.025] text-center text-sm text-slate-500 dark:border-white/15 dark:bg-white/[0.035] dark:text-white/45">
            Results will appear here after the AI workflow completes.
          </div>
        ) : (
          <div className="mt-6 space-y-8">
            {results.map((group, groupIndex) => (
              <ImageResultGroup
                key={group.image}
                group={group}
                preview={previewLookup[group.image]}
                groupIndex={groupIndex}
                totalGroups={results.length}
              />
            ))}
            <UpcomingIntegrations />
          </div>
        )}
      </section>

      {modalOpen && (
        <WorkflowModal
          files={files}
          previews={previews}
          progressPercent={progressPercent}
          activeStep={activeStep}
          doneCount={doneCount}
          useGoogleLens={useGoogleLens}
        />
      )}
    </section>
  );
}

// ─── IMAGE RESULT GROUP ───────────────────────────────────────────────────────
// One block per uploaded image: header + marketplace columns + CLIP row

function ImageResultGroup({ group, preview, groupIndex, totalGroups }) {
  const columbiaMatches = group.columbia_matches || {};
  const listings = group.listings || [];

  // Build a unified per-platform view
  const platformData = PLATFORM_ORDER.map((platform) => {
    const clip = columbiaMatches[platform];
    const marketplace = listings.find((l) => l.platform === platform);
    return { platform, clip, marketplace };
  });

  // Find best similarity score across all sources for this image
  const allScores = platformData.flatMap(({ clip, marketplace }) => {
    const scores = [];
    if (clip?.score != null) scores.push(clip.score);
    if (marketplace?.similarity_score != null) scores.push(marketplace.similarity_score);
    return scores;
  });
  const bestScore = allScores.length ? Math.max(...allScores) : null;
  const bestPlatform = bestScore != null
    ? platformData.find(({ clip, marketplace }) =>
        clip?.score === bestScore || marketplace?.similarity_score === bestScore
      )?.platform
    : null;

  const totalMatches = platformData.filter(({ clip, marketplace }) => clip || marketplace?.url).length;
  const validationLabel = formatStatus(group.status);
  const validationColor =
    group.status === "flagged" ? "text-red-500" :
    group.status === "medium" ? "text-amber-500" :
    "text-emerald-500";

  return (
    <div
      className="image-result-group"
      style={{ animationDelay: `${groupIndex * 100}ms` }}
    >
      {/* ── Group counter ────────────────────────────────────────────────── */}
      <div className="flex items-center gap-3 mb-5">
        <span className="group-counter">{groupIndex + 1}</span>
        <div className="flex-1 h-px bg-slate-950/8 dark:bg-white/8" />
        <span className="text-xs text-slate-400 dark:text-white/30 uppercase tracking-widest">
          Image {groupIndex + 1} of {totalGroups}
        </span>
      </div>
      <div className="image-group-header">
        {/* Left: reference image */}
        <div className="reference-image-wrap">
          {preview ? (
            <img src={preview} alt={group.image} className="reference-image" />
          ) : (
            <div className="reference-image reference-image-placeholder">No preview</div>
          )}
        </div>

        {/* Right: summary */}
        <div className="image-group-meta">
          <p className="text-xs font-semibold uppercase tracking-[0.28em] text-slate-500 dark:text-white/42">
            Reference Image {groupIndex + 1}
          </p>
          <h3 className="mt-2 truncate text-lg font-semibold">{group.image}</h3>

          <div className="mt-4 grid grid-cols-3 gap-3">
            <div className="group-meta-tile">
              <p className="group-meta-label">Best Match</p>
              <p className="group-meta-value text-cyan-600 dark:text-cyan-300">
                {bestScore != null ? `${(bestScore * 100).toFixed(1)}%` : "N/A"}
              </p>
            </div>
            <div className="group-meta-tile">
              <p className="group-meta-label">Validation</p>
              <p className={`group-meta-value ${validationColor}`}>{validationLabel}</p>
            </div>
            <div className="group-meta-tile">
              <p className="group-meta-label">Platforms</p>
              <p className="group-meta-value">{totalMatches}/{PLATFORM_ORDER.length}</p>
            </div>
          </div>

          <div className="mt-4 flex flex-wrap gap-2">
            {PLATFORM_ORDER.map((platform) => (
              <span
                key={platform}
                className={`platform-status-pill ${platformData.find(p => p.platform === platform)?.clip || platformData.find(p => p.platform === platform)?.marketplace?.url ? "is-active" : "is-empty"}`}
              >
                {platform}
              </span>
            ))}
          </div>
        </div>
      </div>

      {/* ── Per-platform cards ───────────────────────────────────────────── */}
      <div className="platform-cards-grid">
        {platformData.map(({ platform, clip, marketplace }, cardIndex) => (
          <PlatformMatchCard
            key={platform}
            platform={platform}
            clip={clip}
            marketplace={marketplace}
            isBest={platform === bestPlatform}
            groupStatus={group.status}
            cardIndex={cardIndex}
          />
        ))}
      </div>
    </div>
  );
}

// ─── PLATFORM MATCH CARD ─────────────────────────────────────────────────────
// Shows CLIP + marketplace data for one platform within one image group

function PlatformMatchCard({ platform, clip, marketplace, isBest, groupStatus, cardIndex }) {
  const hasClip = Boolean(clip);
  const hasMarketplace = Boolean(marketplace?.url);
  const isEmpty = !hasClip && !hasMarketplace;

  const clipScore = clip?.score;
  const marketplaceScore = marketplace?.similarity_score;
  const displayScore = clipScore ?? marketplaceScore;
  const confidence = getConfidence(displayScore);

  const title = clip?.name || marketplace?.product_name || null;
  const price = clip?.price || marketplace?.price || null;
  const imageUrl = clip?.image_url || marketplace?.image_url || null;
  const productUrl = clip?.url || marketplace?.url || null;

  return (
    <article
      className={`platform-card ${isBest ? "is-best-match" : ""} ${isEmpty ? "is-empty" : ""}`}
      style={{ animationDelay: `${cardIndex * 60}ms` }}
    >
      {/* Best match badge */}
      {isBest && (
        <div className="best-match-badge">
          ★ Best Match
        </div>
      )}

      {/* Platform label */}
      <div className="flex items-center justify-between gap-2 mb-4">
        <span className="market-pill">{platform}</span>
        {!isEmpty && (
          <span className={`confidence ${confidence.toLowerCase()}`}>{confidence}</span>
        )}
      </div>

      {isEmpty ? (
        <div className="empty-platform-state">
          <p className="text-sm text-slate-400 dark:text-white/30">No match found</p>
        </div>
      ) : (
        <>
          {/* Product image */}
          {imageUrl && (
            <div className="platform-card-image-wrap">
              <img src={imageUrl} alt={title || platform} className="platform-card-image" />
            </div>
          )}

          {/* Title */}
          {title && (
            <h4 className="mt-3 line-clamp-2 text-sm font-semibold leading-5">{title}</h4>
          )}

          {/* Price */}
          {price && (
            <p className="mt-2 text-sm font-medium text-cyan-600 dark:text-cyan-300">{price}</p>
          )}

          {/* Score tiles */}
          <div className="mt-4 grid grid-cols-2 gap-2 text-xs">
            {hasClip && clipScore != null && (
              <ScoreTile label="CLIP Score" value={`${(clipScore * 100).toFixed(1)}%`} />
            )}
            {hasMarketplace && marketplaceScore != null && (
              <ScoreTile label="Marketplace" value={`${(marketplaceScore * 100).toFixed(1)}%`} />
            )}
            <ScoreTile label="Validation" value={formatStatus(groupStatus)} />
            <ScoreTile
              label="Sources"
              value={[hasClip && "CLIP", hasMarketplace && "Lens"].filter(Boolean).join(" + ")}
            />
          </div>

          {/* Flags */}
          {(marketplace?.price_flag || marketplace?.similarity_flag) && (
            <p className="mt-3 text-xs text-amber-500">⚠ Needs review</p>
          )}

          {/* Link */}
          <div className="mt-4">
            {productUrl ? (
              <a href={productUrl} target="_blank" rel="noreferrer" className="link-button w-full text-center block">
                Open product ↗
              </a>
            ) : (
              <span className="link-button is-disabled w-full text-center block">No link</span>
            )}
          </div>
        </>
      )}
    </article>
  );
}

// ─── VALIDATION CARD ─────────────────────────────────────────────────────────

function ValidationCard({ group, preview, index }) {
  const status = formatStatus(group.status);
  return (
    <article className="result-card" style={{ animationDelay: `${index * 70}ms` }}>
      <div className="flex items-center gap-4">
        {preview && <img src={preview} alt={group.image} className="h-20 w-20 rounded-2xl object-cover" />}
        <div>
          <h3 className="font-semibold">{group.image}</h3>
          <p className="mt-1 text-sm text-slate-500 dark:text-white/48">Validation summary</p>
        </div>
        <span className="status-pill ml-auto">{status}</span>
      </div>
      <div className="mt-5 space-y-2 text-sm text-slate-500 dark:text-white/48">
        <p>Google Lens: {group.google_disabled ? "Disabled" : "Enabled"}</p>
        <p>Columbia matches: {Object.keys(group.columbia_matches || {}).length}</p>
        <p>Marketplace listings: {(group.listings || []).filter((item) => item?.url).length}</p>
      </div>
    </article>
  );
}

// ─── UPCOMING INTEGRATIONS ────────────────────────────────────────────────────

function UpcomingIntegrations() {
  return (
    <div className="upcoming-integrations-row">
      <p className="text-xs font-semibold uppercase tracking-[0.28em] text-slate-400 dark:text-white/30">
        Upcoming integrations
      </p>
      <div className="mt-3 flex flex-wrap items-center gap-3">
        <span className="upcoming-platform-pill">AJIO — Coming Soon</span>
       
      </div>
    </div>
  );
}

// ─── WORKFLOW MODAL ────────────────────────────────────────────────────────────

function WorkflowModal({ files, previews, progressPercent, activeStep, doneCount, useGoogleLens }) {
  const currentPreview = previews[Math.min(doneCount, Math.max(0, previews.length - 1))];
  return (
    <div className="modal-backdrop">
      <div className="workflow-modal">
        <div className="flex items-start justify-between gap-5">
          <div>
            <p className="text-xs font-semibold uppercase tracking-[0.32em] text-cyan-300">AI workflow</p>
            <h2 className="mt-2 text-2xl font-semibold">Processing marketplace intelligence</h2>
          </div>
          <div className="progress-ring" style={{ "--progress": `${progressPercent}%` }}>
            <span>{progressPercent}%</span>
          </div>
        </div>
        <div className="mt-6 flex gap-4">
          {currentPreview && <img src={currentPreview.url} alt={currentPreview.name} className="h-24 w-24 rounded-3xl object-cover" />}
          <div className="min-w-0 flex-1">
            <p className="truncate text-sm font-semibold">{currentPreview?.name || "Preparing upload queue"}</p>
            <p className="mt-1 text-sm text-white/50">{doneCount}/{files.length} uploads complete</p>
            <div className="mt-4 h-2 overflow-hidden rounded-full bg-white/10">
              <div className="h-full rounded-full bg-cyan-300 transition-all duration-500" style={{ width: `${progressPercent}%` }} />
            </div>
          </div>
        </div>
        <div className="mt-6 grid gap-2">
          {WORKFLOW_STEPS.map((step, index) => (
            <div key={step} className={`workflow-step ${index <= activeStep ? "is-active" : ""}`}>
              <span>{index + 1}</span>
              <p>{step}</p>
            </div>
          ))}
        </div>
        <p className="mt-5 text-sm text-white/55">
          {useGoogleLens
            ? "FashionCLIP is ranking similarity while Google Lens gathers external candidates."
            : "FashionCLIP is ranking similarity with Google Lens intentionally disabled."}
        </p>
      </div>
    </div>
  );
}

// ─── IMPROVE DATASET PAGE ──────────────────────────────────────────────────────

function ImproveDatasetPage() {
  const [amazonStatus, setAmazonStatus] = useState("");
  const [myntraStatus, setMyntraStatus] = useState("");
  const [tatacliqStatus, setTatacliqStatus] = useState("");
  const [platformStatus, setPlatformStatus] = useState({});
  const [uploadStatus, setUploadStatus] = useState({});

  useEffect(() => {
    let active = true;
    const loadStatus = async () => {
      try {
        const response = await fetchScraperStatus(120);
        if (active) {
          setPlatformStatus(response?.platforms || {});
        }
      } catch (err) {
        if (active) {
          setPlatformStatus({});
        }
      }
    };
    loadStatus();
    const timer = setInterval(loadStatus, 5000);
    return () => {
      active = false;
      clearInterval(timer);
    };
  }, []);

  const handleUpload = async (platform, fileType, file) => {
    if (!file) return;
    setUploadStatus((prev) => ({ ...prev, [`${platform}-${fileType}`]: "Uploading..." }));
    try {
      await uploadIndexFile(platform, fileType, file);
      setUploadStatus((prev) => ({ ...prev, [`${platform}-${fileType}`]: "Uploaded" }));
    } catch (err) {
      setUploadStatus((prev) => ({ ...prev, [`${platform}-${fileType}`]: "Upload failed" }));
    }
  };

  // AJIO is now rendered as upcoming-only; active scrapers are Amazon, Myntra, TataCliq
  const cards = [
    { platform: "amazon", label: "Amazon", status: amazonStatus, setStatus: setAmazonStatus, startFn: startAmazonScrape, live: platformStatus.amazon || {} },
    { platform: "myntra", label: "Myntra", status: myntraStatus, setStatus: setMyntraStatus, startFn: startMyntraScrape, live: platformStatus.myntra || {} },
    { platform: "tatacliq", label: "Tata Cliq", status: tatacliqStatus, setStatus: setTatacliqStatus, startFn: startTatacliqScrape, live: platformStatus.tatacliq || {} },
    { platform: "ajio", label: "AJIO", upcoming: true, live: {} }
  ];

  return (
    <section className="mx-auto max-w-[1600px] px-4 py-8 sm:px-6 xl:px-8">
      <div className="mb-6">
        <p className="text-xs font-semibold uppercase tracking-[0.32em] text-cyan-600 dark:text-cyan-300">Dataset operations</p>
        <h1 className="mt-3 text-4xl font-semibold tracking-tight">Improve dataset coverage</h1>
      </div>
      <div className="grid gap-5 lg:grid-cols-4">
        {cards.map((card) => (
          <DatasetCard
            key={card.platform}
            platform={card.platform}
            label={card.label}
            status={card.status}
            live={card.live}
            setStatus={card.setStatus}
            startFn={card.startFn}
            upcoming={card.upcoming}
            uploadStatus={uploadStatus}
            onUpload={handleUpload}
          />
        ))}
      </div>
    </section>
  );
}

function DatasetCard({ platform, label, status, live, setStatus, startFn, upcoming, uploadStatus, onUpload }) {
  const handleStart = async () => {
    if (upcoming) return;
    setStatus("Starting...");
    try {
      const response = await startFn();
      setStatus(response?.status === "already_running" ? `${label} scraper already running` : `${label} scraper started`);
    } catch (err) {
      setStatus(`Failed to start ${label} scraper`);
    }
  };

  return (
    <article className={`panel p-5 sm:p-6 ${upcoming ? "upcoming-card" : ""}`}>
      <div className="flex items-start justify-between gap-4">
        <div>
          <p className="text-xs uppercase tracking-[0.3em] text-slate-500 dark:text-white/45">{label}</p>
          <h2 className="mt-3 text-2xl font-semibold">{upcoming ? "Upcoming" : "Active"}</h2>
        </div>
        <span className="status-pill">{upcoming ? "Planned" : live.scraper_running ? "Running" : "Idle"}</span>
      </div>
      {upcoming ? (
        <p className="mt-5 text-sm leading-6 text-slate-500 dark:text-white/48">
          {label} dataset scraping is planned for a future release. Integration is not yet active.
        </p>
      ) : (
        <>
          <div className="mt-5 grid grid-cols-2 gap-3 text-sm">
            <AnalyticsTile label="Indexed" value={`${live.indexed_count || 0}/${live.products_count || 0}`} />
            <AnalyticsTile label="Indexer" value={live.indexer_active ? "Active" : "Idle"} />
          </div>
          <button type="button" onClick={handleStart} className="primary-button mt-5 w-full">
            Start {label} Scraper
          </button>
          {status && <p className="mt-3 text-xs text-slate-500 dark:text-white/45">{status}</p>}
          <div className="mt-5 flex flex-wrap gap-3 text-xs">
            <a className="text-cyan-600 dark:text-cyan-300" href={getIndexFileUrl(platform, "index")}>Download index</a>
            <a className="text-cyan-600 dark:text-cyan-300" href={getIndexFileUrl(platform, "metadata")}>Download metadata</a>
          </div>
          <div className="mt-4 space-y-3 text-xs text-slate-500 dark:text-white/48">
            <label className="block">
              <span>Upload index</span>
              <input className="mt-2 w-full" type="file" onChange={(event) => onUpload(platform, "index", event.target.files?.[0])} />
              <span>{uploadStatus[`${platform}-index`]}</span>
            </label>
            <label className="block">
              <span>Upload metadata</span>
              <input className="mt-2 w-full" type="file" onChange={(event) => onUpload(platform, "metadata", event.target.files?.[0])} />
              <span>{uploadStatus[`${platform}-metadata`]}</span>
            </label>
          </div>
        </>
      )}
    </article>
  );
}

// ─── SHARED UI COMPONENTS ─────────────────────────────────────────────────────

function MetricCard({ label, value, meta }) {
  return (
    <div className="metric-card">
      <p className="text-xs uppercase tracking-[0.26em] text-slate-500 dark:text-white/42">{label}</p>
      <div className="mt-3 flex items-end justify-between gap-4">
        <span className="text-3xl font-semibold tracking-tight">{value}</span>
        <span className="text-xs text-slate-500 dark:text-white/42">{meta}</span>
      </div>
    </div>
  );
}

function AnalyticsTile({ label, value }) {
  return (
    <div className="rounded-2xl border border-slate-950/8 bg-slate-950/[0.025] p-4 dark:border-white/8 dark:bg-white/[0.045]">
      <p className="text-xs text-slate-500 dark:text-white/42">{label}</p>
      <p className="mt-2 text-xl font-semibold">{value}</p>
    </div>
  );
}

function ScoreTile({ label, value }) {
  return (
    <div className="rounded-2xl bg-slate-950/[0.035] p-3 dark:bg-white/[0.055]">
      <p className="text-[10px] uppercase tracking-[0.2em] text-slate-500 dark:text-white/38">{label}</p>
      <p className="mt-1 truncate font-semibold">{value}</p>
    </div>
  );
}

function ResultTab({ active, onClick, children }) {
  return (
    <button type="button" onClick={onClick} className={`tab-button ${active ? "is-active" : ""}`}>
      {children}
    </button>
  );
}

// ─── UTILITIES ────────────────────────────────────────────────────────────────

function getConfidence(score) {
  if (score === undefined || score === null) return "Unknown";
  if (score >= 0.88) return "High";
  if (score >= 0.72) return "Medium";
  return "Low";
}

function formatStatus(status) {
  if (status === "flagged") return "Review";
  if (status === "medium") return "Medium";
  return "Accurate";
}

// ─── CSS ADDITIONS (inject into your stylesheet) ──────────────────────────────
// Add these rules to your existing CSS file alongside the current styles.
//
// .image-result-group {
//   animation: fadeUp 0.4s ease both;
//   border: 1px solid rgba(0,0,0,0.07);
//   border-radius: 1.75rem;
//   background: rgba(255,255,255,0.55);
//   padding: 1.5rem;
// }
// .dark .image-result-group {
//   border-color: rgba(255,255,255,0.08);
//   background: rgba(255,255,255,0.035);
// }
// .image-group-header {
//   display: flex;
//   gap: 1.5rem;
//   align-items: flex-start;
//   padding-bottom: 1.5rem;
//   border-bottom: 1px solid rgba(0,0,0,0.07);
//   margin-bottom: 1.5rem;
// }
// .dark .image-group-header { border-color: rgba(255,255,255,0.08); }
// .reference-image-wrap { flex-shrink: 0; }
// .reference-image {
//   width: 130px;
//   height: 130px;
//   border-radius: 1rem;
//   object-fit: cover;
//   border: 1px solid rgba(0,0,0,0.1);
// }
// .dark .reference-image { border-color: rgba(255,255,255,0.1); }
// .reference-image-placeholder {
//   display: grid;
//   place-items: center;
//   background: rgba(0,0,0,0.06);
//   font-size: 0.7rem;
//   color: rgba(0,0,0,0.4);
// }
// .dark .reference-image-placeholder { background: rgba(255,255,255,0.06); color: rgba(255,255,255,0.3); }
// .image-group-meta { flex: 1; min-width: 0; }
// .group-meta-tile {
//   background: rgba(0,0,0,0.03);
//   border: 1px solid rgba(0,0,0,0.06);
//   border-radius: 0.75rem;
//   padding: 0.6rem 0.75rem;
// }
// .dark .group-meta-tile { background: rgba(255,255,255,0.04); border-color: rgba(255,255,255,0.07); }
// .group-meta-label { font-size: 0.65rem; text-transform: uppercase; letter-spacing: 0.2em; color: rgba(0,0,0,0.45); }
// .dark .group-meta-label { color: rgba(255,255,255,0.38); }
// .group-meta-value { margin-top: 0.2rem; font-size: 0.95rem; font-weight: 600; }
// .platform-status-pill {
//   font-size: 0.65rem;
//   text-transform: uppercase;
//   letter-spacing: 0.2em;
//   padding: 0.25rem 0.65rem;
//   border-radius: 999px;
//   border: 1px solid;
// }
// .platform-status-pill.is-active {
//   border-color: rgba(6,182,212,0.4);
//   background: rgba(6,182,212,0.1);
//   color: #0891b2;
// }
// .dark .platform-status-pill.is-active { color: #67e8f9; }
// .platform-status-pill.is-empty {
//   border-color: rgba(0,0,0,0.1);
//   color: rgba(0,0,0,0.35);
// }
// .dark .platform-status-pill.is-empty { border-color: rgba(255,255,255,0.1); color: rgba(255,255,255,0.3); }
// .platform-cards-grid {
//   display: grid;
//   gap: 1rem;
//   grid-template-columns: repeat(auto-fill, minmax(220px, 1fr));
// }
// .platform-card {
//   position: relative;
//   border: 1px solid rgba(0,0,0,0.08);
//   border-radius: 1.25rem;
//   padding: 1.25rem;
//   background: rgba(255,255,255,0.7);
//   transition: box-shadow 0.2s, border-color 0.2s;
//   animation: fadeUp 0.35s ease both;
// }
// .dark .platform-card { background: rgba(255,255,255,0.04); border-color: rgba(255,255,255,0.08); }
// .platform-card.is-best-match {
//   border-color: rgba(6,182,212,0.45);
//   box-shadow: 0 0 0 1px rgba(6,182,212,0.2), 0 4px 24px rgba(6,182,212,0.12);
// }
// .platform-card.is-empty { opacity: 0.55; }
// .best-match-badge {
//   position: absolute;
//   top: -0.6rem;
//   left: 1rem;
//   background: linear-gradient(135deg, #0891b2, #06b6d4);
//   color: #fff;
//   font-size: 0.6rem;
//   font-weight: 700;
//   text-transform: uppercase;
//   letter-spacing: 0.18em;
//   padding: 0.2rem 0.6rem;
//   border-radius: 999px;
// }
// .platform-card-image-wrap {
//   width: 100%;
//   height: 120px;
//   border-radius: 0.75rem;
//   overflow: hidden;
//   background: rgba(0,0,0,0.04);
// }
// .dark .platform-card-image-wrap { background: rgba(255,255,255,0.04); }
// .platform-card-image { width: 100%; height: 100%; object-fit: cover; }
// .empty-platform-state {
//   min-height: 80px;
//   display: grid;
//   place-items: center;
// }
// .upcoming-integrations-row {
//   padding: 1rem 1.25rem;
//   border: 1px dashed rgba(0,0,0,0.1);
//   border-radius: 1rem;
//   background: rgba(0,0,0,0.015);
// }
// .dark .upcoming-integrations-row { border-color: rgba(255,255,255,0.08); background: rgba(255,255,255,0.02); }
// .upcoming-platform-pill {
//   font-size: 0.7rem;
//   text-transform: uppercase;
//   letter-spacing: 0.2em;
//   padding: 0.3rem 0.75rem;
//   border-radius: 999px;
//   border: 1px dashed rgba(0,0,0,0.15);
//   color: rgba(0,0,0,0.35);
// }
// .dark .upcoming-platform-pill { border-color: rgba(255,255,255,0.12); color: rgba(255,255,255,0.3); }
//
// .group-counter {
//   display: grid;
//   place-items: center;
//   width: 1.75rem;
//   height: 1.75rem;
//   border-radius: 50%;
//   background: rgba(6,182,212,0.15);
//   color: #0891b2;
//   font-size: 0.7rem;
//   font-weight: 700;
//   flex-shrink: 0;
// }
// .dark .group-counter { background: rgba(6,182,212,0.18); color: #67e8f9; }

// ─── APP ROOT ──────────────────────────────────────────────────────────────────

export default function App() {
  return (
    <BrowserRouter>
      <AppShell>
        <Routes>
          <Route path="/" element={<DashboardPage />} />
          <Route path="/accurate-search" element={<AccurateSearchWorkspace />} />
          <Route path="/workspace" element={<AccurateSearchWorkspace />} />
          <Route path="/improve" element={<ImproveDatasetPage />} />
        </Routes>
      </AppShell>
    </BrowserRouter>
  );
}