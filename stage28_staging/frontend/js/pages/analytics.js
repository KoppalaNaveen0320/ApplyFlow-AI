/**
 * ApplyFlow AI — Analytics Dashboard (Real Backend Aggregations)
 */
(function () {
  document.addEventListener("DOMContentLoaded", async () => {
    const auth = window.ApplyFlow?.auth;
    const api = window.ApplyFlow?.api;
    const utils = window.ApplyFlow?.utils;
    if (!auth || !api || !utils) return;

    const user = await auth.requireAuth();
    if (!user) return;

    const timeframeSelect = document.getElementById("an-timeframe");
    const exportBtn = document.getElementById("an-export-btn");
    const alertEl = document.getElementById("an-alert");

    const totalAppsEl = document.getElementById("an-total-apps");
    const totalJobsEl = document.getElementById("an-total-jobs");
    const submittedEl = document.getElementById("an-submitted");
    const interviewsEl = document.getElementById("an-interviews");
    const interviewRateEl = document.getElementById("an-interview-rate");
    const pendingEl = document.getElementById("an-pending");
    const failedSubEl = document.getElementById("an-failed-sub");
    const successRateEl = document.getElementById("an-success-rate");

    const trendSvg = document.getElementById("an-trend-svg");
    const trendLabels = document.getElementById("an-trend-labels");
    const donutEl = document.getElementById("an-donut");
    const donutTotalEl = document.getElementById("an-donut-total");
    const donutLegendEl = document.getElementById("an-donut-legend");
    const categoriesEl = document.getElementById("an-categories");
    const breakdownEl = document.getElementById("an-status-breakdown");

    let latestData = null;

    function renderLineChart(trends) {
      if (!trendSvg || !trendLabels) return;
      const chartWrap = trendSvg.parentElement;
      const existingEmpty = chartWrap?.querySelector(".an-chart-empty");
      if (existingEmpty) existingEmpty.remove();
      const hasValues = Array.isArray(trends) && trends.some((t) => (t.submitted || 0) > 0 || (t.pending || 0) > 0);
      if (!trends || !trends.length || !hasValues) {
        trendSvg.innerHTML = "";
        trendLabels.innerHTML = "";
        if (chartWrap) {
          chartWrap.classList.add("is-empty");
          const msg = document.createElement("div");
          msg.className = "af-empty-state an-chart-empty";
          msg.innerHTML = "<strong>No application trend activity yet</strong><p style='margin:0;'>Trends populate once applications are queued or submitted in this period.</p>";
          chartWrap.appendChild(msg);
        }
        return;
      }
      chartWrap?.classList.remove("is-empty");

      const maxY = Math.max(1, ...trends.map((t) => Math.max(t.submitted || 0, t.pending || 0)));
      const width = 600;
      const height = 180;
      const padTop = 14;
      const usableH = height - padTop;
      const stepX = trends.length > 1 ? width / (trends.length - 1) : width;

      const ptsSub = trends.map((t, i) => {
        const x = Math.round(i * stepX);
        const y = Math.round(height - ((t.submitted || 0) / maxY) * usableH);
        return [x, y];
      });
      const ptsPend = trends.map((t, i) => {
        const x = Math.round(i * stepX);
        const y = Math.round(height - ((t.pending || 0) / maxY) * usableH);
        return [x, y];
      });

      const subPath = ptsSub.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x} ${y}`).join(" ");
      const areaPath = `${subPath} L${ptsSub[ptsSub.length - 1][0]} ${height} L0 ${height} Z`;
      const pendPath = ptsPend.map(([x, y], i) => `${i === 0 ? "M" : "L"}${x} ${y}`).join(" ");

      trendSvg.innerHTML = `
        <path class="area" d="${areaPath}" />
        <path class="line" d="${subPath}" />
        <path class="line line--amber" d="${pendPath}" />
        ${ptsSub.map(([x, y]) => `<circle cx="${x}" cy="${y}" r="3.5" fill="var(--brand)" />`).join("")}
      `;
      trendLabels.innerHTML = trends.map((t) => `<span>${utils.escapeHtml(t.label)}</span>`).join("");
    }

    function renderDonut(data) {
      const sub = data.submitted || 0;
      const pend = data.pending || 0;
      const failRej = (data.failed || 0) + (data.rejected || 0);
      const total = sub + pend + failRej;

      if (donutTotalEl) donutTotalEl.textContent = String(total);
      if (donutEl) {
        if (total === 0) {
          donutEl.style.background = "var(--surface-2)";
        } else {
          const p1 = Math.round((sub / total) * 100);
          const p2 = p1 + Math.round((pend / total) * 100);
          donutEl.style.background = `conic-gradient(var(--brand) 0 ${p1}%, var(--warning) ${p1}% ${p2}%, var(--attention) ${p2}% 100%)`;
        }
      }
      if (donutLegendEl) {
        donutLegendEl.innerHTML = `
          <div><span><i class="blue"></i>Submitted &amp; Interview</span><b>${sub}</b></div>
          <div><span><i class="amber"></i>Pending / Queue</span><b>${pend}</b></div>
          <div><span><i class="coral"></i>Failed / Rejected</span><b>${failRej}</b></div>
        `;
      }
    }

    function renderCategories(categories) {
      if (!categoriesEl) return;
      if (!categories || !categories.length) {
        categoriesEl.innerHTML = `<div class="af-empty-state" style="margin-top:14px;"><strong>No job sources recorded</strong><p style="margin:0;">Save jobs in Job Workspace to see distribution here.</p></div>`;
        return;
      }
      const maxCount = Math.max(1, ...categories.map((c) => c.count));
      categoriesEl.innerHTML = categories
        .map((c) => {
          const pct = Math.round((c.count / maxCount) * 100);
          return `
            <div class="category-row">
              <div><span>${utils.escapeHtml(c.name)}</span><b>${c.count}</b></div>
              <div class="progress-wrap"><div class="progress"><span style="width: ${pct}%"></span></div></div>
            </div>
          `;
        })
        .join("");
    }

    function renderStatusBreakdown(countsByStatus, totalApps) {
      if (!breakdownEl) return;
      const entries = Object.entries(countsByStatus || {});
      if (!totalApps) {
        breakdownEl.innerHTML = `<div class="af-empty-state" style="margin-top:14px;"><strong>No application records yet</strong><p style="margin:0;">Create and approve applications to track status breakdown.</p></div>`;
        return;
      }
      const maxVal = Math.max(1, ...entries.map(([, v]) => v));
      breakdownEl.innerHTML = entries
        .map(([status, count]) => {
          const pct = Math.round((count / maxVal) * 100);
          return `
            <div class="performance-row">
              <span><i style="width: ${pct}%"></i>${utils.escapeHtml(status.replace(/_/g, " "))}</span>
              <b>${count}</b>
            </div>
          `;
        })
        .join("");
    }

    let requestId = 0;
    const report = document.getElementById("an-report");
    const retry = document.getElementById("an-retry");
    retry.addEventListener("click", loadAnalytics);
    async function loadAnalytics() {
      const current = ++requestId;
      latestData = null;
      exportBtn.disabled = true;
      retry.hidden = report.hidden = true;
      alertEl.textContent = "Loading report...";
      const days = Number(timeframeSelect?.value ?? 30);
      try {
        const data = await api.get(`/applications/analytics?days=${days}`);
        if (current !== requestId) return;
        document.getElementById("an-resumes").textContent = data.resumes_used;
        document.getElementById("an-practice").textContent = data.practice_sessions;
        document.getElementById("an-period").textContent = days
          ? "Six intervals over the last " + days + " days"
          : "Last six weeks";

        if (totalAppsEl) totalAppsEl.textContent = String(data.total_applications || 0);
        if (totalJobsEl) totalJobsEl.textContent = `${data.total_jobs || 0} saved jobs`;
        if (submittedEl) submittedEl.textContent = String(data.submitted || 0);
        if (interviewsEl) interviewsEl.textContent = String(data.reached_interview ?? data.interviews ?? 0);
        if (interviewRateEl) interviewRateEl.textContent = `${data.interview_conversion_rate || 0}% of ${data.ever_submitted ?? data.submitted} submitted`;
        if (pendingEl) pendingEl.textContent = String(data.pending || 0);
        if (failedSubEl) failedSubEl.textContent = `${data.failed || 0} failed · ${data.rejected || 0} rejected`;
        if (successRateEl) successRateEl.textContent = `${data.submission_success_rate || 0}%`;

        renderLineChart(data.trends || []);
        renderDonut(data);
        renderCategories(data.categories || []);
        renderStatusBreakdown(data.counts_by_status || {}, data.total_applications || 0);
        latestData = data;
        exportBtn.disabled = false;
        report.hidden = false;
        alertEl.textContent = "";
      } catch (err) {
        if (current !== requestId) return;
        alertEl.textContent = "";
        retry.hidden = false;
        utils.showBannerMessage(alertEl, err.message || "Failed to load analytics.", "error");
      }
    }

    timeframeSelect?.addEventListener("change", loadAnalytics);

    exportBtn?.addEventListener("click", () => {
      if (!latestData) return;
      const blob = new Blob([JSON.stringify(latestData, null, 2)], { type: "application/json" });
      const url = URL.createObjectURL(blob);
      const a = document.createElement("a");
      a.href = url;
      a.download = `applyflow-analytics-${latestData.days}d.json`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });

    await loadAnalytics();
  });
})();
