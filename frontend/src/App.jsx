import { useEffect, useMemo, useState } from "react";
import { BrowserRouter, Route, Routes, useNavigate } from "react-router-dom";
import * as XLSX from "xlsx";
import {
  openGoogleProfile,
  scrapeProductsStream,
  startAmazonScrape,
  startMyntraScrape,
  startAjioScrape,
  startTatacliqScrape,
  fetchScraperStatus,
  getIndexFileUrl,
  uploadIndexFile
} from "./api";

const PLATFORM_ORDER = ["amazon", "myntra", "ajio", "tatacliq"];

function SearchPage() {
  const [files, setFiles] = useState([]);
  const [previews, setPreviews] = useState([]);
  const [results, setResults] = useState([]);
  const [progressByImage, setProgressByImage] = useState({});
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [isDragging, setIsDragging] = useState(false);
  const [showProcess, setShowProcess] = useState(false);
  const [disableGoogle, setDisableGoogle] = useState(false);
  const [profileStatus, setProfileStatus] = useState("");
  const navigate = useNavigate();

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

  const previewLookup = useMemo(() => {
    return previews.reduce((acc, item) => {
      acc[item.name] = item.url;
      return acc;
    }, {});
  }, [previews]);

  const handleFiles = (selectedFiles) => {
    setError("");
    setResults([]);
    setProgressByImage({});
    if (!selectedFiles.length) {
      setFiles([]);
      return;
    }
    setFiles(selectedFiles);
  };

  const handleFileChange = (event) => {
    const selected = event.target.files ? Array.from(event.target.files) : [];
    handleFiles(selected);
  };

  const handleDragOver = (event) => {
    event.preventDefault();
    setIsDragging(true);
  };

  const handleDragLeave = () => {
    setIsDragging(false);
  };

  const handleDrop = (event) => {
    event.preventDefault();
    setIsDragging(false);
    const dropped = event.dataTransfer?.files ? Array.from(event.dataTransfer.files) : [];
    handleFiles(dropped);
  };

  const handleSearch = async () => {
    if (!files.length) {
      setError("Please choose at least one image to search.");
      return;
    }
    setLoading(true);
    setError("");
    setResults([]);
    setProgressByImage(
      files.reduce((acc, file) => {
        acc[file.name] = "Processing";
        return acc;
      }, {})
    );

    try {
      await scrapeProductsStream(
        files,
        { showProcess, disableGoogle },
        {
          onResult: (item) => {
            setResults((prev) => {
              const next = prev.filter((entry) => entry.image !== item.image);
              return [...next, item];
            });
            setProgressByImage((prev) => ({
              ...prev,
              [item.image]: "Complete"
            }));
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
            setLoading(false);
          }
        }
      );
    } catch (err) {
      setError(err.message || "Scrape failed.");
      setLoading(false);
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
          Source: "google_images",
          Platform: platform,
          ProductName: entry?.product_name || "Not Found",
          Price: entry?.price || "Not Found",
          Url: entry?.url || "",
          SimilarityScore: entry?.similarity_score
        });
      });

      const columbiaMatches = group.columbia_matches || {};
      PLATFORM_ORDER.forEach((platform) => {
        const match = columbiaMatches[platform];
        if (!match) {
          return;
        }
        rows.push({
          Image: group.image,
          Source: "columbia_data",
          Platform: platform,
          ProductName: match.name || "",
          Price: match.price || "",
          Url: match.url || "",
          SimilarityScore: match.score
        });
      });
    });

    const worksheet = XLSX.utils.json_to_sheet(rows);
    const workbook = XLSX.utils.book_new();
    XLSX.utils.book_append_sheet(workbook, worksheet, "Results");
    XLSX.writeFile(workbook, "scrape-results.xlsx");
  };

  const handleOpenProfile = async () => {
    setProfileStatus("Opening...");
    try {
      const response = await openGoogleProfile();
      if (response?.status === "already_open") {
        setProfileStatus("Profile already open");
      } else {
        setProfileStatus("Chrome opened for login");
      }
    } catch (err) {
      setProfileStatus("Failed to open profile");
    }
  };

  const subtitle = useMemo(() => {
    if (!results.length) {
      return "Upload product photos to match marketplace listings and a Myntra visual lookup.";
    }
    return `Processed ${results.length} uploaded images.`;
  }, [results.length]);

  return (
    <div className="min-h-screen bg-sand text-ink">
      <div className="page-glow"></div>
      <header className="mx-auto max-w-6xl px-6 pt-12">
        <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
          <div className="space-y-4">
            <p className="text-sm uppercase tracking-[0.4em] text-ink/60">Columbia Visual Search</p>
            <h1 className="text-4xl font-display leading-tight md:text-6xl">
              Marketplace lookups from a single photo.
            </h1>
            <p className="max-w-xl text-lg text-ink/70">{subtitle}</p>
          </div>
          <div className="flex flex-col items-end gap-3">
            <div className="flex flex-wrap items-center justify-end gap-3">
              <button
                type="button"
                onClick={handleOpenProfile}
                className="rounded-full border border-ink/10 bg-white/70 px-4 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink/70"
              >
                Load profile
              </button>
              <button
                type="button"
                onClick={() => setShowProcess((prev) => !prev)}
                className={`rounded-full border px-4 py-2 text-xs font-semibold uppercase tracking-[0.2em] transition ${
                  showProcess
                    ? "border-ember/60 bg-ember/10 text-ember"
                    : "border-ink/10 bg-white/70 text-ink/70"
                }`}
              >
                Show the process
              </button>
              <button
                type="button"
                onClick={() => setDisableGoogle((prev) => !prev)}
                className={`rounded-full border px-4 py-2 text-xs font-semibold uppercase tracking-[0.2em] transition ${
                  disableGoogle
                    ? "border-ink/70 bg-ink text-white"
                    : "border-ink/10 bg-white/70 text-ink/70"
                }`}
              >
                Accurate results
              </button>
              <button
                type="button"
                onClick={() => navigate("/improve")}
                className="rounded-full border border-ink/10 bg-white/70 px-4 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink/70"
              >
                Improve dataset
              </button>
            </div>
            {profileStatus && (
              <p className="text-xs text-ink/50">{profileStatus}</p>
            )}
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 pb-16 pt-12">
        <section className="grid gap-8 lg:grid-cols-[1.1fr_1fr]">
          <div className="rounded-3xl border border-ink/10 bg-white/80 p-8 shadow-card">
            <h2 className="text-2xl font-semibold">Upload reference images</h2>
            <p className="mt-2 text-sm text-ink/60">
              Drag and drop or click to upload up to 50 images for marketplace checks and Columbia
              verification.
            </p>

            <div className="mt-6 flex flex-col gap-4">
              <label
                className={`flex h-44 w-full cursor-pointer items-center justify-center rounded-2xl border-2 border-dashed text-sm text-ink/60 transition ${
                  isDragging
                    ? "border-ember/60 bg-ember/10"
                    : "border-ink/20 bg-ink/[0.02]"
                }`}
                onDragOver={handleDragOver}
                onDragLeave={handleDragLeave}
                onDrop={handleDrop}
              >
                <input
                  type="file"
                  accept="image/*"
                  multiple
                  className="hidden"
                  onChange={handleFileChange}
                />
                {previews.length ? "Replace images" : "Drop images here or click to upload"}
              </label>

              {previews.length > 0 && (
                <div className="grid gap-3 md:grid-cols-2">
                  {previews.map((item) => (
                    <div key={item.url} className="overflow-hidden rounded-2xl border border-ink/10">
                      <img src={item.url} alt={item.name} className="h-40 w-full object-cover" />
                    </div>
                  ))}
                </div>
              )}

              <button
                type="button"
                onClick={handleSearch}
                disabled={loading}
                className="rounded-2xl bg-ink px-6 py-3 text-sm font-semibold text-white transition hover:translate-y-[-2px] hover:shadow-card disabled:cursor-not-allowed disabled:opacity-60"
              >
                {loading ? "Scraping..." : "Start marketplace scrape"}
              </button>

              {error && <p className="text-sm text-red-600">{error}</p>}

              {files.length > 0 && (
                <div className="rounded-2xl border border-ink/10 bg-white/70 p-4 text-sm text-ink/70">
                  <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Live progress</p>
                  <div className="mt-3 space-y-2">
                    {files.map((file, index) => (
                      <div key={file.name} className="flex flex-wrap items-center gap-2">
                        <span className="text-ink/60">
                          Image {index + 1}/{files.length}
                        </span>
                        <span className="font-semibold text-ink">{file.name}</span>
                        <span className="text-ink/50">—</span>
                        <span className="text-ink/70">
                          {progressByImage[file.name] || (loading ? "Queued" : "Idle")}
                        </span>
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          </div>

          <div className="rounded-3xl border border-ink/10 bg-white/80 p-8 shadow-card">
            <h2 className="text-2xl font-semibold">What you will see</h2>
            <ul className="mt-4 space-y-3 text-sm text-ink/70">
              <li>1. Google Images matches from Amazon, Myntra, Ajio, and Tata Cliq.</li>
              <li>2. FashionSigLIP similarity checks against the uploaded photo.</li>
              <li>3. Columbia dataset validation if Google similarity is under 85%.</li>
            </ul>
            <div className="mt-8 rounded-2xl bg-ink text-white">
              <div className="p-6">
                <p className="text-xs uppercase tracking-[0.3em] text-white/60">Tip</p>
                <p className="mt-2 text-lg font-semibold">Use straight-on product photos for best results.</p>
              </div>
            </div>
          </div>
        </section>

        <section className="mt-12">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <h2 className="text-2xl font-semibold">Results</h2>
            {results.length > 0 && (
              <button
                type="button"
                onClick={handleExport}
                className="rounded-2xl border border-ink/20 bg-white px-4 py-2 text-sm font-semibold text-ink transition hover:-translate-y-0.5 hover:shadow-card"
              >
                Export to Excel
              </button>
            )}
          </div>

          {results.length === 0 ? (
            <div className="mt-6 rounded-3xl border border-ink/10 bg-white/70 p-8 text-sm text-ink/60">
              Upload images to see marketplace matches and CLIP + FAISS results.
            </div>
          ) : (
            <div className="mt-6 space-y-8">
              {results.map((group) => {
                const byPlatform = (group.listings || []).reduce((acc, item) => {
                  acc[item.platform] = item;
                  return acc;
                }, {});

                const statusLabel =
                  group.status === "flagged"
                    ? "Flagged - verify"
                    : group.status === "medium"
                      ? "Medium accuracy"
                      : "Accurate";

                return (
                  <div key={group.image} className="rounded-3xl border border-ink/10 bg-white/80 p-6">
                    <div className="flex flex-wrap items-center justify-between gap-4">
                      <div>
                        <h3 className="text-lg font-semibold">{group.image}</h3>
                        <p className="text-sm text-ink/60">
                          {progressByImage[group.image] || "Complete"}
                        </p>
                      </div>
                      <div className="flex items-center gap-3">
                        <span
                          className={`rounded-full px-3 py-1 text-xs font-semibold uppercase tracking-[0.2em] ${
                            group.status === "flagged"
                              ? "bg-red-100 text-red-700"
                              : group.status === "medium"
                                ? "bg-amber-100 text-amber-700"
                                : "bg-emerald-100 text-emerald-700"
                          }`}
                        >
                          {statusLabel}
                        </span>
                        {previewLookup[group.image] && (
                          <img
                            src={previewLookup[group.image]}
                            alt={group.image}
                            className="h-16 w-16 rounded-2xl border border-ink/10 object-cover"
                          />
                        )}
                      </div>
                    </div>

                    <div className="mt-6 grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                      {PLATFORM_ORDER.map((platform) => {
                        const entry = byPlatform[platform];
                        const similarityPct = entry?.similarity_score
                          ? (entry.similarity_score * 100).toFixed(1)
                          : null;

                        return (
                          <details
                            key={platform}
                            className="group rounded-2xl border border-ink/10 bg-white/70 p-4"
                          >
                            <summary className="cursor-pointer list-none">
                              <div className="flex items-start justify-between gap-3">
                                <div>
                                  <p className="text-xs uppercase tracking-[0.3em] text-ink/40">
                                    {platform}
                                  </p>
                                  <p className="mt-2 text-sm font-semibold text-ink">
                                    {entry?.product_name || "Not Found"}
                                  </p>
                                  <p className="mt-1 text-sm text-ink/70">
                                    {entry?.price || "Price unavailable"}
                                  </p>
                                </div>
                                {entry?.image_url ? (
                                  <img
                                    src={entry.image_url}
                                    alt={entry.product_name || platform}
                                    className="h-14 w-14 rounded-xl border border-ink/10 object-cover"
                                  />
                                ) : null}
                              </div>
                              <div className="mt-3 flex flex-wrap gap-2 text-xs text-ink/60">
                                {similarityPct && <span>Similarity {similarityPct}%</span>}
                                {entry?.price_flag && <span className="text-red-600">Price flag</span>}
                                {entry?.similarity_flag && (
                                  <span className="text-amber-600">Low match</span>
                                )}
                              </div>
                            </summary>
                            <div className="mt-4 space-y-2 text-xs text-ink/60">
                              <p>{entry?.url ? "Listing available" : "No listing url"}</p>
                              {entry?.url && (
                                <a
                                  href={entry.url}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="text-ember"
                                >
                                  Open listing
                                </a>
                              )}
                            </div>
                          </details>
                        );
                      })}
                    </div>

                    {group.columbia_matches && (
                      <div className="mt-6 rounded-2xl border border-ink/10 bg-ink/[0.02] p-4 text-sm">
                        <p className="text-xs uppercase tracking-[0.3em] text-ink/50">Columbia data</p>
                        <div className="mt-4 grid gap-3 md:grid-cols-2">
                          {PLATFORM_ORDER.map((platform) => {
                            const match = group.columbia_matches[platform];
                            return (
                              <div
                                key={platform}
                                className="rounded-2xl border border-ink/10 bg-white/70 p-4"
                              >
                                <p className="text-xs uppercase tracking-[0.3em] text-ink/50">
                                  {platform}
                                </p>
                                {match ? (
                                  <>
                                    <p className="mt-2 font-semibold text-ink">{match.name}</p>
                                    <p className="text-ink/70">{match.price}</p>
                                    <p className="text-ink/50">
                                      Similarity {(match.score * 100).toFixed(1)}%
                                    </p>
                                    {match.url && (
                                      <a
                                        href={match.url}
                                        target="_blank"
                                        rel="noreferrer"
                                        className="text-ember"
                                      >
                                        Open Columbia item
                                      </a>
                                    )}
                                  </>
                                ) : (
                                  <p className="mt-2 text-ink/60">No match yet.</p>
                                )}
                              </div>
                            );
                          })}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      </main>
    </div>
  );
}

function ImproveDatasetPage() {
  const [amazonStatus, setAmazonStatus] = useState("");
  const [myntraStatus, setMyntraStatus] = useState("");
  const [ajioStatus, setAjioStatus] = useState("");
  const [tatacliqStatus, setTatacliqStatus] = useState("");
  const [platformStatus, setPlatformStatus] = useState({});
  const [uploadStatus, setUploadStatus] = useState({});
  const navigate = useNavigate();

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

  const formatEta = (seconds) => {
    if (seconds === null || seconds === undefined) {
      return "—";
    }
    if (seconds <= 0) {
      return "Done";
    }
    const minutes = Math.floor(seconds / 60);
    const remaining = seconds % 60;
    if (minutes >= 60) {
      const hours = Math.floor(minutes / 60);
      const mins = minutes % 60;
      return `${hours}h ${mins}m`;
    }
    return `${minutes}m ${remaining}s`;
  };

  const handleUpload = async (platform, fileType, file) => {
    if (!file) {
      return;
    }
    setUploadStatus((prev) => ({
      ...prev,
      [`${platform}-${fileType}`]: "Uploading..."
    }));

    try {
      await uploadIndexFile(platform, fileType, file);
      setUploadStatus((prev) => ({
        ...prev,
        [`${platform}-${fileType}`]: "Uploaded"
      }));
    } catch (err) {
      setUploadStatus((prev) => ({
        ...prev,
        [`${platform}-${fileType}`]: "Upload failed"
      }));
    }
  };

  const handleStartAmazon = async () => {
    setAmazonStatus("Starting...");
    try {
      const response = await startAmazonScrape();
      if (response?.status === "already_running") {
        setAmazonStatus("Amazon scraper already running");
      } else {
        setAmazonStatus("Amazon scraper started");
      }
    } catch (err) {
      setAmazonStatus("Failed to start Amazon scraper");
    }
  };

  const handleStartMyntra = async () => {
    setMyntraStatus("Starting...");
    try {
      const response = await startMyntraScrape();
      if (response?.status === "already_running") {
        setMyntraStatus("Myntra scraper already running");
      } else {
        setMyntraStatus("Myntra scraper started");
      }
    } catch (err) {
      setMyntraStatus("Failed to start Myntra scraper");
    }
  };

  const handleStartAjio = async () => {
    setAjioStatus("Starting...");
    try {
      const response = await startAjioScrape();
      if (response?.status === "already_running") {
        setAjioStatus("Ajio scraper already running");
      } else {
        setAjioStatus("Ajio scraper started");
      }
    } catch (err) {
      setAjioStatus("Failed to start Ajio scraper");
    }
  };

  const handleStartTatacliq = async () => {
    setTatacliqStatus("Starting...");
    try {
      const response = await startTatacliqScrape();
      if (response?.status === "already_running") {
        setTatacliqStatus("Tata Cliq scraper already running");
      } else {
        setTatacliqStatus("Tata Cliq scraper started");
      }
    } catch (err) {
      setTatacliqStatus("Failed to start Tata Cliq scraper");
    }
  };

  const amazonLive = platformStatus.amazon || {};
  const myntraLive = platformStatus.myntra || {};
  const ajioLive = platformStatus.ajio || {};
  const tatacliqLive = platformStatus.tatacliq || {};

  return (
    <div className="min-h-screen bg-sand text-ink">
      <div className="page-glow"></div>
      <header className="mx-auto max-w-6xl px-6 pt-12">
        <div className="flex flex-col gap-6 md:flex-row md:items-end md:justify-between">
          <div className="space-y-4">
            <p className="text-sm uppercase tracking-[0.4em] text-ink/60">Dataset Management</p>
            <h1 className="text-4xl font-display leading-tight md:text-6xl">
              Improve dataset coverage.
            </h1>
            <p className="max-w-xl text-lg text-ink/70">
              Manage scrapers and embeddings for each marketplace.
            </p>
          </div>
          <button
            type="button"
            onClick={() => navigate("/")}
            className="rounded-full border border-ink/10 bg-white/70 px-4 py-2 text-xs font-semibold uppercase tracking-[0.2em] text-ink/70"
          >
            Back to search
          </button>
        </div>
      </header>

      <main className="mx-auto max-w-6xl px-6 pb-16 pt-12">
        <section className="grid gap-6 lg:grid-cols-2">
          <div className="rounded-3xl border border-ink/10 bg-white/80 p-6 shadow-card">
            <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Amazon</p>
            <h2 className="mt-3 text-2xl font-semibold">Active</h2>
            <p className="mt-2 text-sm text-ink/60">
              Amazon scraper is wired to collect Columbia listings.
            </p>
            <p className="mt-3 text-sm text-ink/60">
              Scraper {amazonLive.scraper_running ? "Running" : "Idle"} · Indexer{" "}
              {amazonLive.indexer_active ? "Active" : "Idle"}
            </p>
            <p className="mt-1 text-sm text-ink/60">
              Indexed {amazonLive.indexed_count || 0}/{amazonLive.products_count || 0} · ETA{" "}
              {formatEta(amazonLive.eta_seconds)}
            </p>
            <button
              type="button"
              onClick={handleStartAmazon}
              className="mt-5 rounded-2xl bg-ink px-5 py-2 text-sm font-semibold text-white"
            >
              Start Amazon Scraper
            </button>
            {amazonStatus && <p className="mt-2 text-xs text-ink/50">{amazonStatus}</p>}

            <div className="mt-5 flex flex-wrap gap-3 text-xs">
              <a className="text-ember" href={getIndexFileUrl("amazon", "index")}>
                Download index
              </a>
              <a className="text-ember" href={getIndexFileUrl("amazon", "metadata")}>
                Download metadata
              </a>
            </div>

            <div className="mt-3 space-y-2 text-xs text-ink/60">
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("amazon", "index", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["amazon-index"]}</span>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("amazon", "metadata", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["amazon-metadata"]}</span>
              </div>
            </div>

            <div className="mt-5 grid gap-3">
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Scraper log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(amazonLive.scraper_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Indexer log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(amazonLive.indexer_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
            </div>
          </div>

          <div className="rounded-3xl border border-ink/10 bg-white/80 p-6 shadow-card">
            <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Myntra</p>
            <h2 className="mt-3 text-2xl font-semibold">Active</h2>
            <p className="mt-2 text-sm text-ink/60">Scrapes Columbia listings and updates embeddings.</p>
            <p className="mt-3 text-sm text-ink/60">
              Scraper {myntraLive.scraper_running ? "Running" : "Idle"} · Indexer{" "}
              {myntraLive.indexer_active ? "Active" : "Idle"}
            </p>
            <p className="mt-1 text-sm text-ink/60">
              Indexed {myntraLive.indexed_count || 0}/{myntraLive.products_count || 0} · ETA{" "}
              {formatEta(myntraLive.eta_seconds)}
            </p>
            <button
              type="button"
              onClick={handleStartMyntra}
              className="mt-5 rounded-2xl bg-ink px-5 py-2 text-sm font-semibold text-white"
            >
              Start Myntra Scraper
            </button>
            {myntraStatus && <p className="mt-2 text-xs text-ink/50">{myntraStatus}</p>}

            <div className="mt-5 flex flex-wrap gap-3 text-xs">
              <a className="text-ember" href={getIndexFileUrl("myntra", "index")}>
                Download index
              </a>
              <a className="text-ember" href={getIndexFileUrl("myntra", "metadata")}>
                Download metadata
              </a>
            </div>

            <div className="mt-3 space-y-2 text-xs text-ink/60">
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("myntra", "index", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["myntra-index"]}</span>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("myntra", "metadata", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["myntra-metadata"]}</span>
              </div>
            </div>

            <div className="mt-5 grid gap-3">
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Scraper log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(myntraLive.scraper_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Indexer log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(myntraLive.indexer_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
            </div>
          </div>

          <div className="rounded-3xl border border-ink/10 bg-white/80 p-6 shadow-card">
            <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Ajio</p>
            <h2 className="mt-3 text-2xl font-semibold">Active</h2>
            <p className="mt-2 text-sm text-ink/60">Scrapes Columbia listings and updates embeddings.</p>
            <p className="mt-3 text-sm text-ink/60">
              Scraper {ajioLive.scraper_running ? "Running" : "Idle"} · Indexer{" "}
              {ajioLive.indexer_active ? "Active" : "Idle"}
            </p>
            <p className="mt-1 text-sm text-ink/60">
              Indexed {ajioLive.indexed_count || 0}/{ajioLive.products_count || 0} · ETA{" "}
              {formatEta(ajioLive.eta_seconds)}
            </p>
            <button
              type="button"
              onClick={handleStartAjio}
              className="mt-5 rounded-2xl bg-ink px-5 py-2 text-sm font-semibold text-white"
            >
              Start Ajio Scraper
            </button>
            {ajioStatus && <p className="mt-2 text-xs text-ink/50">{ajioStatus}</p>}

            <div className="mt-5 flex flex-wrap gap-3 text-xs">
              <a className="text-ember" href={getIndexFileUrl("ajio", "index")}>
                Download index
              </a>
              <a className="text-ember" href={getIndexFileUrl("ajio", "metadata")}>
                Download metadata
              </a>
            </div>

            <div className="mt-3 space-y-2 text-xs text-ink/60">
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("ajio", "index", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["ajio-index"]}</span>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("ajio", "metadata", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["ajio-metadata"]}</span>
              </div>
            </div>

            <div className="mt-5 grid gap-3">
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Scraper log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(ajioLive.scraper_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Indexer log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(ajioLive.indexer_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
            </div>
          </div>

          <div className="rounded-3xl border border-ink/10 bg-white/80 p-6 shadow-card">
            <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Tata Cliq</p>
            <h2 className="mt-3 text-2xl font-semibold">Active</h2>
            <p className="mt-2 text-sm text-ink/60">Scrapes Columbia listings and updates embeddings.</p>
            <p className="mt-3 text-sm text-ink/60">
              Scraper {tatacliqLive.scraper_running ? "Running" : "Idle"} · Indexer{" "}
              {tatacliqLive.indexer_active ? "Active" : "Idle"}
            </p>
            <p className="mt-1 text-sm text-ink/60">
              Indexed {tatacliqLive.indexed_count || 0}/{tatacliqLive.products_count || 0} · ETA{" "}
              {formatEta(tatacliqLive.eta_seconds)}
            </p>
            <button
              type="button"
              onClick={handleStartTatacliq}
              className="mt-5 rounded-2xl bg-ink px-5 py-2 text-sm font-semibold text-white"
            >
              Start Tata Cliq Scraper
            </button>
            {tatacliqStatus && <p className="mt-2 text-xs text-ink/50">{tatacliqStatus}</p>}

            <div className="mt-5 flex flex-wrap gap-3 text-xs">
              <a className="text-ember" href={getIndexFileUrl("tatacliq", "index")}>
                Download index
              </a>
              <a className="text-ember" href={getIndexFileUrl("tatacliq", "metadata")}>
                Download metadata
              </a>
            </div>

            <div className="mt-3 space-y-2 text-xs text-ink/60">
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("tatacliq", "index", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["tatacliq-index"]}</span>
              </div>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  type="file"
                  onChange={(event) =>
                    handleUpload("tatacliq", "metadata", event.target.files?.[0])
                  }
                />
                <span>{uploadStatus["tatacliq-metadata"]}</span>
              </div>
            </div>

            <div className="mt-5 grid gap-3">
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Scraper log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(tatacliqLive.scraper_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
              <div className="rounded-2xl border border-ink/10 bg-white/70 p-3">
                <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Indexer log</p>
                <pre className="mt-2 max-h-40 overflow-auto text-xs text-ink/60">
                  {(tatacliqLive.indexer_log || []).join("\n") || "No logs yet."}
                </pre>
              </div>
            </div>
          </div>
        </section>

        <section className="mt-10 rounded-3xl border border-ink/10 bg-white/80 p-6 shadow-card">
          <h2 className="text-2xl font-semibold">Embedding files</h2>
          <div className="mt-4 grid gap-4 md:grid-cols-2">
            <div className="rounded-2xl border border-ink/10 bg-white/70 p-4">
              <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Amazon</p>
              <ul className="mt-3 space-y-2 text-sm text-ink/70">
                <li>columbia_data/products.json</li>
                <li>columbia_data/embeddings.index</li>
                <li>columbia_data/metadata.pkl</li>
              </ul>
            </div>
            <div className="rounded-2xl border border-ink/10 bg-white/70 p-4">
              <p className="text-xs uppercase tracking-[0.3em] text-ink/40">Other platforms</p>
              <ul className="mt-3 space-y-2 text-sm text-ink/70">
                <li>columbia_data/myntra_columbia_products.json</li>
                <li>columbia_data/embeddings_myntra.index</li>
                <li>columbia_data/metadata_myntra.pkl</li>
                <li>columbia_data/ajio_products.json</li>
                <li>columbia_data/embeddings_ajio.index</li>
                <li>columbia_data/metadata_ajio.pkl</li>
                <li>columbia_data/tatacliq_products.json</li>
                <li>columbia_data/embeddings_tatacliq.index</li>
                <li>columbia_data/metadata_tatacliq.pkl</li>
              </ul>
            </div>
          </div>
        </section>
      </main>
    </div>
  );
}

export default function App() {
  return (
    <BrowserRouter>
      <Routes>
        <Route path="/" element={<SearchPage />} />
        <Route path="/improve" element={<ImproveDatasetPage />} />
      </Routes>
    </BrowserRouter>
  );
}
