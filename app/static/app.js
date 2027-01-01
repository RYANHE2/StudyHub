"use strict";

const csrfToken = document.querySelector('meta[name="csrf-token"]').content;

async function postJson(url, body) {
  const response = await fetch(url, {
    method: "POST",
    headers: { "Content-Type": "application/json", "X-CSRFToken": csrfToken },
    body: JSON.stringify(body),
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.error || "The server could not handle the request.");
  return data;
}

// XMLHttpRequest rather than fetch, because fetch cannot report upload progress.
function sendToStorage(url, fields, file, onProgress) {
  return new Promise((resolve, reject) => {
    const form = new FormData();
    for (const [name, value] of Object.entries(fields)) form.append(name, value);
    form.append("file", file); // S3 ignores any field after the file
    const request = new XMLHttpRequest();
    request.open("POST", url);
    request.upload.onprogress = (event) => {
      if (event.lengthComputable) onProgress(event.loaded / event.total);
    };
    request.onload = () => request.status < 300
      ? resolve()
      : reject(new Error("Storage refused the file. Please try again."));
    request.onerror = () => reject(new Error("The file could not be sent to storage. Check your connection."));
    request.send(form);
  });
}

for (const form of document.querySelectorAll("form.upload")) {
  const button = form.querySelector("button");
  const progress = form.querySelector("progress");
  const status = form.querySelector(".status");

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = form.elements.file.files[0];
    button.disabled = true;
    status.className = "status";
    status.textContent = "Uploading…";
    progress.hidden = false;
    progress.value = 0;
    try {
      const upload = await postJson(form.dataset.start, {
        name: file.name,
        size: file.size,
        tags: form.elements.tags ? form.elements.tags.value : "",
        file_id: form.dataset.fileId ? Number(form.dataset.fileId) : null,
      });
      await sendToStorage(upload.url, upload.fields, file, (done) => { progress.value = done; });
      status.textContent = "Saving…";
      const saved = await postJson(form.dataset.complete, { token: upload.token });
      window.location.assign(saved.url);
    } catch (error) {
      status.className = "status error";
      status.textContent = error.message;
      progress.hidden = true;
      button.disabled = false;
    }
  });
}

for (const form of document.querySelectorAll("form[data-confirm]")) {
  form.addEventListener("submit", (event) => {
    if (!window.confirm(form.dataset.confirm)) event.preventDefault();
  });
}
