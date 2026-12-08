// run the accuracy test from the page, one question at a time,
// so you can watch each result appear live.
const DELAY_SECONDS = 20; // pause between questions so the free AI tier doesn't rate-limit us

const runButton = document.getElementById("run-accuracy");
const runStatus = document.getElementById("run-status");
const csrfToken = document.querySelector("[name=csrfmiddlewaretoken]").value;
const rows = Array.from(document.querySelectorAll("tr[data-run-url]"));

function wait(seconds) {
  return new Promise((resolve) => setTimeout(resolve, seconds * 1000));
}

function showResult(row, label, pillClass, details) {
  const pill = row.querySelector(".status-pill");
  pill.textContent = label;
  pill.className = "status-pill " + pillClass;
  row.querySelector(".case-details").textContent = details;
}

function percent(part, whole) {
  return whole ? Math.round((part / whole) * 100) + "%" : "–";
}

runButton.addEventListener("click", async () => {
  runButton.disabled = true;
  rows.forEach((row) => showResult(row, "Waiting", "status-unknown", ""));
  let passed = 0;
  let retrievalChecked = 0;
  let retrievalHits = 0;

  for (let i = 0; i < rows.length; i++) {
    const row = rows[i];
    if (i > 0) {
      runStatus.textContent = `Waiting ${DELAY_SECONDS} seconds before question ${i + 1} of ${rows.length}...`;
      await wait(DELAY_SECONDS);
    }
    runStatus.textContent = `Asking question ${i + 1} of ${rows.length}...`;
    showResult(row, "Running", "status-pending", "");

    try {
      const response = await fetch(row.dataset.runUrl, {
        method: "POST",
        headers: { "X-CSRFToken": csrfToken },
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || "Server error");

      if (result.passed) passed++;
      if ("retrieval" in result.checks) {
        retrievalChecked++;
        if (result.checks.retrieval) retrievalHits++;
      }
      showResult(
        row,
        result.passed ? "Pass" : "Fail",
        result.passed ? "status-indexed" : "status-pending",
        [result.error, ...result.problems].filter(Boolean).join(" · ")
      );
    } catch (error) {
      showResult(row, "Fail", "status-pending", error.message);
    }

    document.getElementById("summary-passed").textContent = `${passed}/${i + 1}`;
    document.getElementById("summary-accuracy").textContent = percent(passed, i + 1);
    document.getElementById("summary-retrieval").textContent = percent(retrievalHits, retrievalChecked);
  }

  runStatus.textContent = `Done: ${passed} of ${rows.length} passed.`;
  runButton.disabled = false;
});