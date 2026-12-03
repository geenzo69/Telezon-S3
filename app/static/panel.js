			const state = {
				token: "",
				user: null,
				buckets: [],
				bucket: "",
				prefix: "",
				encryptionEnabled: false,
				object: null,
				transferObjects: [],
				transferMode: "copy",
				entries: [],
				selected: new Set(),
				sortKey: "name",
				sortDirection: 1,
				thumbnailObserver: null,
				thumbnailUrls: new Set(),
			};
			const loginPage = document.querySelector("#login-page");
			const panel = document.querySelector("#panel");
			const iconNames = {
				folder: "folder",
				image: "image",
				text: "file-text",
				file: "file",
			};

			function createLucideIcon(name) {
				const icon = document.createElement("i");
				icon.dataset.lucide = name;
				icon.setAttribute("aria-hidden", "true");

				return icon;
			}

			function renderIcons(root = document) {
				if (window.lucide?.createIcons) window.lucide.createIcons({ root });
			}

			function setStatus(element, message, error = false) {
				element.textContent = message;
				element.classList.toggle("error", error);
			}

			async function api(url, options = {}) {
				const headers = new Headers(options.headers || {});
				if (state.token) headers.set("Authorization", `Bearer ${state.token}`);
				const response = await fetch(url, { ...options, headers });
				if (response.status === 204) return null;
				const payload = await response.json().catch(() => ({}));
				if (!response.ok) {
					if (response.status === 401 || response.status === 403) showLogin();
					throw new Error(payload.detail || `Request failed (${response.status})`);
				}
				return payload;
			}

			function showLogin() {
				state.token = "";
				panel.hidden = true;
				loginPage.hidden = false;
			}

			function formatSize(bytes) {
				if (bytes < 1024) return `${bytes} B`;
				if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
				if (bytes < 1024 * 1024 * 1024) return `${(bytes / 1024 / 1024).toFixed(1)} MB`;
				return `${(bytes / 1024 / 1024 / 1024).toFixed(1)} GB`;
			}

			function formatDate(value) {
				if (!value) return { relative: "—", full: "" };
				const date = new Date(value);
				const seconds = Math.round((date.getTime() - Date.now()) / 1000);
				const steps = [[60, "second"], [3600, "minute"], [86400, "hour"], [604800, "day"], [2629800, "week"], [31557600, "month"], [Infinity, "year"]];
				let previous = 1;
				let relative = "";
				for (const [limit, unit] of steps) {
					if (Math.abs(seconds) < limit) {
						relative = new Intl.RelativeTimeFormat("en", { numeric: "auto" }).format(Math.round(seconds / previous), unit);
						break;
					}
					previous = limit;
				}
				return { relative, full: new Intl.DateTimeFormat("en", { dateStyle: "full", timeStyle: "long" }).format(date) };
			}

			function objectUrl(bucket, path) {
				return `/api/v1/panel/objects/${encodeURIComponent(bucket)}/${path.split("/").map(encodeURIComponent).join("/")}`;
			}

			function publicObjectUrl(bucket, path) {
				const encodedPath = path.split("/").map(encodeURIComponent).join("/");

				return new URL(`/${encodeURIComponent(bucket)}/${encodedPath}`, window.location.origin).href;
			}

			async function copyText(value) {
				if (navigator.clipboard?.writeText && window.isSecureContext) {
					await navigator.clipboard.writeText(value);

					return;
				}
				const input = document.createElement("textarea");
				input.value = value;
				input.style.position = "fixed";
				input.style.opacity = "0";
				document.body.append(input);
				input.select();
				const copied = document.execCommand("copy");
				input.remove();
				if (!copied) throw new Error("Clipboard access is unavailable.");
			}

			async function copyObjectUrl(path) {
				try {
					await copyText(publicObjectUrl(state.bucket, path));
					setStatus(document.querySelector("#panel-status"), "Object URL copied.");
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			}

			function objectIcon(contentType = "", path = "") {
				if (contentType.startsWith("image/") || /\.(avif|bmp|gif|jpe?g|png|svg|webp)$/i.test(path)) return "image";
				if (contentType.startsWith("text/") || /\.(txt|md|csv|json|xml|log)$/i.test(path)) return "text";
				return "file";
			}

			function createIcon(kind) {
				const icon = document.createElement("span");
				icon.className = "entry-icon";
				icon.setAttribute("aria-hidden", "true");
				icon.append(createLucideIcon(iconNames[kind]));
				return icon;
			}

			function addPairRow(container, type, pair = { key: "", value: "" }) {
				const row = document.createElement("div");
				row.className = "pair-row";
				const key = document.createElement("input");
				key.type = "text";
				key.value = pair.key;
				key.setAttribute("aria-label", `${type} key`);
				key.autocomplete = "off";
				const value = document.createElement("input");
				value.type = "text";
				value.value = pair.value;
				value.setAttribute("aria-label", `${type} value`);
				value.autocomplete = "off";
				const remove = document.createElement("button");
				remove.type = "button";
				remove.className = "secondary remove-pair";
				remove.textContent = "×";
				remove.setAttribute("aria-label", `Remove ${type}`);
				remove.addEventListener("click", () => row.remove());
				row.append(key, value, remove);
				container.append(row);

				return key;
			}

			function renderPairs(container, type, pairs) {
				container.replaceChildren();
				for (const [key, value] of Object.entries(pairs || {})) addPairRow(container, type, { key, value });
			}

			function collectPairs(container, type, limit = Infinity) {
				const pairs = {};
				for (const row of container.querySelectorAll(".pair-row")) {
					const [keyInput, valueInput] = row.querySelectorAll("input");
					const key = keyInput.value.trim();
					const value = valueInput.value.trim();
					if (!key && !value) continue;
					if (!key) throw new Error(`${type} keys cannot be empty.`);
					if (Object.hasOwn(pairs, key)) throw new Error(`${type} keys must be unique.`);
					pairs[key] = value;
				}
				if (Object.keys(pairs).length > limit) throw new Error(`An object can have at most ${limit} ${type.toLowerCase()}.`);

				return pairs;
			}

			function openDialog(id) {
				document.querySelector(`#${id}`).showModal();
			}

			function clearThumbnails() {
				state.thumbnailObserver?.disconnect();
				for (const url of state.thumbnailUrls) URL.revokeObjectURL(url);
				state.thumbnailUrls.clear();
			}

			async function loadBuckets() {
				state.buckets = await api("/api/v1/panel/buckets");
				const list = document.querySelector("#bucket-list");
				list.replaceChildren();
				document.querySelector("#bucket-total").textContent = state.buckets.length;
				for (const bucket of state.buckets) {
					const button = document.createElement("button");
					button.type = "button";
					button.className = "bucket-item";
					button.setAttribute("aria-current", String(bucket.name === state.bucket));
					const name = document.createElement("span");
					name.className = "bucket-name";
					name.textContent = bucket.name;
					const meta = document.createElement("span");
					meta.className = "bucket-meta";
					const size = document.createElement("span");
					size.className = "bucket-size";
					size.textContent = `${formatSize(bucket.size)} used`;
					meta.append(size);
					button.append(name, meta);
					button.addEventListener("click", () => selectBucket(bucket.name));
					list.append(button);
				}
				if (!state.buckets.some((bucket) => bucket.name === state.bucket)) state.bucket = state.buckets[0]?.name || "";
				if (state.bucket) {
					await loadObjects();
				} else {
					state.prefix = "";
					state.entries = [];
					document.querySelector("#selected-bucket").textContent = "No buckets";
					document.querySelector("#bucket-description").textContent = "Create a bucket to start storing objects.";
					document.querySelector("#object-list").replaceChildren();
					document.querySelector("#object-count").textContent = "0 items";
					document.querySelector("#breadcrumbs").replaceChildren();
					document.querySelector("#drop-zone").hidden = true;
					document.querySelector("#open-upload").disabled = true;
					document.querySelector("#open-folder").disabled = true;
					document.querySelector("#bucket-settings").hidden = true;
					document.querySelector("#object-list").innerHTML = '<tr><td colspan="6" class="empty-state"><div class="empty-state-inner"><span class="empty-state-title">No buckets yet</span><span class="empty-state-copy">Create a bucket to start storing objects.</span></div></td></tr>';
				}
				updateSidebarToggle();
			}

			async function selectBucket(name) {
				state.bucket = name;
				state.prefix = "";
				state.selected.clear();
				document.querySelector("#prefix-filter").value = "";
				document.body.classList.remove("sidebar-open");
				document.querySelector("#toggle-sidebar").setAttribute("aria-expanded", "false");
				await loadBuckets();
			}

			function updateSidebarToggle() {
				const button = document.querySelector("#toggle-sidebar");
				button.setAttribute("aria-expanded", String(document.body.classList.contains("sidebar-open")));
			}

			function renderBreadcrumbs() {
				const nav = document.querySelector("#breadcrumbs");
				nav.replaceChildren();
				const parts = state.prefix.split("/").filter(Boolean);
				const crumbs = [{ label: state.bucket, prefix: "" }];
				let accumulated = "";
				for (const part of parts) {
					accumulated += `${part}/`;
					crumbs.push({ label: part, prefix: accumulated });
				}
				crumbs.forEach((crumb, index) => {
					if (index > 0) {
						const separator = document.createElement("span");
						separator.className = "breadcrumb-separator";
						separator.textContent = "/";
						nav.append(separator);
					}
					const button = document.createElement("button");
					button.type = "button";
					button.textContent = crumb.label;
					button.setAttribute("aria-current", String(index === crumbs.length - 1 ? "page" : "false"));
					button.addEventListener("click", async () => {
						state.prefix = crumb.prefix;
						state.selected.clear();
						await loadObjects();
					});
					nav.append(button);
				});
			}

			async function loadObjects() {
				if (!state.bucket) return;
				const url = new URL(`/api/v1/panel/objects?bucket_name=${encodeURIComponent(state.bucket)}`, window.location.origin);
				url.searchParams.set("prefix", state.prefix + document.querySelector("#prefix-filter").value);
				const objects = await api(url);
				const rows = new Map();
				for (const object of objects) {
					const remainder = object.path.slice(state.prefix.length);
					if (!remainder) continue;
					const slash = remainder.indexOf("/");
					if (slash >= 0) {
						const folder = remainder.slice(0, slash);
						if (folder) rows.set(`folder:${folder}`, { kind: "folder", name: folder });
					} else if (object.path.endsWith("/")) {
						const folder = remainder.slice(0, -1);
						if (folder) rows.set(`folder:${folder}`, { kind: "folder", name: folder });
					} else {
						rows.set(`object:${object.path}`, { kind: "object", name: remainder, object });
					}
				}
				state.entries = [...rows.values()];
				state.selected.clear();
				document.querySelector("#selected-bucket").textContent = state.bucket;
				document.querySelector("#bucket-description").textContent = `${formatSize(state.buckets.find((bucket) => bucket.name === state.bucket)?.size || 0)} used`;
				document.querySelector("#open-upload").disabled = false;
				document.querySelector("#open-folder").disabled = false;
				document.querySelector("#bucket-settings").hidden = false;
				document.querySelector("#drop-zone").hidden = false;
				renderBreadcrumbs();
				renderEntries();
			}

			function renderEntries() {
				clearThumbnails();
				const list = document.querySelector("#object-list");
				list.replaceChildren();
				const entries = [...state.entries].sort((left, right) => {
					if (left.kind !== right.kind) return left.kind === "folder" ? -1 : 1;
					let comparison = 0;
					if (state.sortKey === "size") comparison = (left.object?.size || 0) - (right.object?.size || 0);
					else if (state.sortKey === "updated_at") comparison = new Date(left.object?.updated_at || 0) - new Date(right.object?.updated_at || 0);
					else comparison = left.name.localeCompare(right.name, undefined, { sensitivity: "base", numeric: true });
					return comparison * state.sortDirection;
				});
				document.querySelector("#object-count").textContent = `${entries.length} ${entries.length === 1 ? "item" : "items"}`;
				updateSortButtons();
				if (!entries.length) {
					const row = document.createElement("tr");
					const cell = document.createElement("td");
					cell.colSpan = 6;
					cell.className = "empty-state";
					const content = document.createElement("div");
					content.className = "empty-state-inner";
					const icon = document.createElement("span");
					icon.className = "empty-state-icon";
					icon.append(createLucideIcon(iconNames.folder));
					const title = document.createElement("span");
					title.className = "empty-state-title";
					title.textContent = document.querySelector("#prefix-filter").value ? "No matching objects" : "This folder is empty";
					const copy = document.createElement("span");
					copy.className = "empty-state-copy";
					copy.textContent = document.querySelector("#prefix-filter").value ? "Try a different filter." : "Upload a file or drop it here to get started.";
					content.append(icon, title, copy);
					if (!document.querySelector("#prefix-filter").value) {
						const upload = document.createElement("button");
						upload.type = "button";
						upload.className = "primary";
						upload.textContent = "Upload a file";
						upload.addEventListener("click", () => openUploadDialog());
						content.append(upload);
					}
					cell.append(content);
					row.append(cell);
					list.append(row);
					renderIcons(row);
					updateSelectionToolbar();
					return;
				}
				for (const entry of entries) list.append(createEntryRow(entry));
				renderIcons(list);
				setupThumbnails();
				updateSelectionToolbar();
				updateSelectVisible(entries);
			}

			function createCell(label, className = "") {
				const cell = document.createElement("td");
				cell.dataset.label = label;
				if (className) cell.className = className;
				return cell;
			}

			function createEntryRow(entry) {
				const row = document.createElement("tr");
				const selectCell = createCell("Select", "select-cell");
				const nameCell = createCell("Name", "name-cell");
				const sizeCell = createCell("Size");
				const dateCell = createCell("Updated", "date-cell");
				const accessCell = createCell("Access");
				const actionsCell = createCell("Actions", "actions-cell");
				if (entry.kind === "folder") {
					selectCell.hidden = true;
					nameCell.append(createIcon("folder"));
					const button = document.createElement("button");
					button.type = "button";
					button.className = "folder-link";
					button.textContent = entry.name;
					button.addEventListener("click", async () => {
						state.prefix += `${entry.name}/`;
						state.selected.clear();
						document.querySelector("#prefix-filter").value = "";
						await loadObjects();
					});
					nameCell.append(button);
					sizeCell.textContent = "—";
					dateCell.textContent = "—";
					accessCell.textContent = "—";
					actionsCell.hidden = true;
				} else {
					const object = entry.object;
					const checkbox = document.createElement("input");
					checkbox.type = "checkbox";
					checkbox.className = "select-box object-select";
					checkbox.checked = state.selected.has(object.path);
					checkbox.setAttribute("aria-label", `Select ${entry.name}`);
					checkbox.addEventListener("change", () => {
						if (checkbox.checked) state.selected.add(object.path);
						else state.selected.delete(object.path);
						updateSelectionToolbar();
						updateSelectVisible();
					});
					selectCell.append(checkbox);
					const kind = objectIcon(object.content_type, object.path);
					if (kind === "image") {
						const thumbnail = document.createElement("img");
						thumbnail.className = "thumbnail";
						thumbnail.alt = "";
						thumbnail.loading = "lazy";
						thumbnail.hidden = true;
						thumbnail.dataset.thumbnailPath = object.path;
						nameCell.append(thumbnail);
						nameCell.append(createIcon(kind));
					} else nameCell.append(createIcon(kind));
					const nameContent = document.createElement("span");
					nameContent.className = "name-content";
					const name = document.createElement("span");
					name.className = "name-text";
					name.textContent = entry.name;
					nameContent.append(name);
					if (object.encrypted) {
						const encrypted = document.createElement("span");
						encrypted.className = "name-subtitle";
						encrypted.textContent = "AES-256-GCM encrypted";
						nameContent.append(encrypted);
					}
					nameCell.append(nameContent);
					sizeCell.textContent = formatSize(object.size);
					const date = formatDate(object.updated_at);
					const time = document.createElement("time");
					time.textContent = date.relative;
					time.dateTime = object.updated_at || "";
					time.title = date.full;
					time.setAttribute("aria-label", date.full ? `${date.relative}, ${date.full}` : date.relative);
					time.tabIndex = 0;
					dateCell.append(time);
					const access = document.createElement("span");
					access.className = `access-badge${object.public_read ? " public" : ""}`;
					access.textContent = object.public_read ? "Public" : "Private";
					accessCell.append(access);
					actionsCell.append(createObjectActions(object));
				}
				row.append(selectCell, nameCell, sizeCell, dateCell, accessCell, actionsCell);
				return row;
			}

			function createObjectActions(object) {
				const actions = document.createElement("div");
				actions.className = "row-actions-inner";
				const download = document.createElement("button");
				download.type = "button";
				download.className = "primary download-action";
				download.append(createLucideIcon("download"));
				const downloadLabel = document.createElement("span");
				downloadLabel.textContent = "Download";
				download.append(downloadLabel);
				download.addEventListener("click", () => downloadObject(object.path));
				const menu = document.createElement("details");
				menu.className = "action-menu";
				const summary = document.createElement("summary");
				summary.className = "more-button";
				summary.append(createLucideIcon("ellipsis"));
				summary.setAttribute("aria-label", `More actions for ${object.path}`);
				const popover = document.createElement("div");
				popover.className = "menu-popover";
				const addAction = (label, icon, handler, dangerous = false) => {
					const button = document.createElement("button");
					button.type = "button";
					button.append(createLucideIcon(icon));
					const text = document.createElement("span");
					text.textContent = label;
					button.append(text);
					if (dangerous) button.className = "danger";
					button.addEventListener("click", () => {
						menu.open = false;
						handler();
					});
					popover.append(button);
				};
				addAction("Manage properties", "settings-2", () => editProperties(object));
				addAction("Copy URL", "link", () => copyObjectUrl(object.path));
				addAction("Copy object", "copy", () => openTransfer(object, "copy"));
				addAction("Move", "move-right", () => openTransfer(object, "move"));
				const divider = document.createElement("span");
				divider.className = "menu-divider";
				popover.append(divider);
				addAction("Delete", "trash-2", () => deleteObject(object.path), true);
				menu.append(summary, popover);
				actions.append(download, menu);
				return actions;
			}

			function setupThumbnails() {
				const images = document.querySelectorAll("img[data-thumbnail-path]");
				if (!images.length) return;
				if (!("IntersectionObserver" in window)) {
					images.forEach((image) => loadThumbnail(image));
					return;
				}
				state.thumbnailObserver = new IntersectionObserver((observed) => {
					for (const item of observed) {
						if (!item.isIntersecting) continue;
						state.thumbnailObserver.unobserve(item.target);
						loadThumbnail(item.target);
					}
				}, { rootMargin: "120px" });
				images.forEach((image) => state.thumbnailObserver.observe(image));
			}

			async function loadThumbnail(image) {
				try {
					const response = await fetch(objectUrl(state.bucket, image.dataset.thumbnailPath), { headers: { Authorization: `Bearer ${state.token}` } });
					if (!response.ok) return;
					const url = URL.createObjectURL(await response.blob());
					state.thumbnailUrls.add(url);
					image.src = url;
					image.hidden = false;
					const icon = image.parentElement.querySelector(".entry-icon");
					if (icon) icon.hidden = true;
				} catch {
					return;
				}
			}

			function updateSortButtons() {
				document.querySelector("#mobile-sort").value = `${state.sortKey}:${state.sortDirection}`;
				for (const button of document.querySelectorAll(".sort-button")) {
					const active = button.dataset.sort === state.sortKey;
					button.setAttribute("aria-pressed", String(active));
					button.querySelector(".sort-indicator").textContent = active ? (state.sortDirection === 1 ? "↑" : "↓") : "";
					button.closest("th").setAttribute("aria-sort", active ? (state.sortDirection === 1 ? "ascending" : "descending") : "none");
				}
			}

			function updateSelectVisible(renderedEntries) {
				const entries = renderedEntries || [...state.entries];
				const paths = entries.filter((entry) => entry.kind === "object").map((entry) => entry.object.path);
				const selectedCount = paths.filter((path) => state.selected.has(path)).length;
				const selectAll = document.querySelector("#select-visible");
				selectAll.checked = paths.length > 0 && selectedCount === paths.length;
				selectAll.indeterminate = selectedCount > 0 && selectedCount < paths.length;
				selectAll.disabled = paths.length === 0;
			}

			function updateSelectionToolbar() {
				const count = state.selected.size;
				document.querySelector("#selection-toolbar").hidden = count === 0;
				document.querySelector("#selection-count").textContent = `${count} selected`;
			}

			async function downloadObject(path) {
				try {
					const response = await fetch(objectUrl(state.bucket, path), { headers: { Authorization: `Bearer ${state.token}` } });
					if (!response.ok) {
						const payload = await response.json().catch(() => ({}));
						throw new Error(payload.detail || `Request failed (${response.status})`);
					}
					const link = document.createElement("a");
					const url = URL.createObjectURL(await response.blob());
					link.href = url;
					link.download = path.split("/").pop() || "object";
					link.click();
					setTimeout(() => URL.revokeObjectURL(url), 1000);
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			}

			async function deleteObject(path) {
				if (!window.confirm(`Delete object "${path}"? This cannot be undone.`)) return;
				try {
					await api(objectUrl(state.bucket, path), { method: "DELETE" });
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), "Object deleted.");
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			}

			function editProperties(object) {
				state.object = object;
				document.querySelector("#object-access").value = object.public_read ? "public-read" : "private";
				renderPairs(document.querySelector("#object-metadata"), "Metadata", object.metadata);
				renderPairs(document.querySelector("#object-tags"), "Tag", object.tags);
				setStatus(document.querySelector("#properties-status"), "");
				openDialog("properties-dialog");
			}

			function openTransfer(object, mode) {
				state.object = object;
				state.transferObjects = [object];
				state.transferMode = mode;
				configureTransferDialog(object.path);
			}

			function openBulkMove() {
				state.transferObjects = [...state.selected].map((path) => state.entries.find((entry) => entry.kind === "object" && entry.object.path === path)?.object).filter(Boolean);
				state.transferMode = "batch-move";
				configureTransferDialog(state.prefix, true);
			}

			function configureTransferDialog(destination, batch = false) {
				const mode = batch ? "move" : state.transferMode;
				document.querySelector("#transfer-title").textContent = batch ? `Move ${state.transferObjects.length} objects` : `${mode === "copy" ? "Copy" : "Move"} object`;
				document.querySelector("#submit-transfer").textContent = batch ? "Move objects" : mode === "copy" ? "Copy object" : "Move object";
				document.querySelector("#destination-key-label").textContent = batch ? "Destination folder" : "Destination object key";
				const select = document.querySelector("#destination-bucket");
				select.replaceChildren();
				for (const bucket of state.buckets) {
					const option = document.createElement("option");
					option.value = bucket.name;
					option.textContent = bucket.name;
					option.selected = bucket.name === state.bucket;
					select.append(option);
				}
				document.querySelector("#destination-key").value = destination;
				setStatus(document.querySelector("#transfer-status"), "");
				openDialog("transfer-dialog");
			}

			function openUploadDialog(files) {
				const input = document.querySelector("#object-file");
				if (files) input.files = files;
				else input.value = "";
				document.querySelector("#object-key").value = files?.length === 1 ? `${state.prefix}${files[0].name}` : state.prefix;
				document.querySelector("#object-key").disabled = Boolean(files && files.length > 1);
				document.querySelector("#upload-progress").hidden = true;
				document.querySelector("#upload-progress-bar").value = 0;
				setStatus(document.querySelector("#upload-status"), "");
				openDialog("upload-dialog");
			}

			function uploadFile(file, path, encrypted, progress) {
				return new Promise((resolve, reject) => {
					const request = new XMLHttpRequest();
					const form = new FormData();
					form.set("bucket_name", state.bucket);
					form.set("path", path);
					form.set("encrypted", String(encrypted));
					form.set("file", file);
					request.open("POST", "/api/v1/panel/objects");
					request.setRequestHeader("Authorization", `Bearer ${state.token}`);
					request.upload.addEventListener("progress", (event) => {
						if (event.lengthComputable) progress(event.loaded / event.total);
					});
					request.addEventListener("load", () => {
						let payload = {};
						try { payload = JSON.parse(request.responseText); } catch { payload = {}; }
						if (request.status >= 200 && request.status < 300) resolve(payload);
						else {
							if (request.status === 401 || request.status === 403) showLogin();
							reject(new Error(payload.detail || `Upload failed (${request.status})`));
						}
					});
					request.addEventListener("error", () => reject(new Error("Upload failed. Check your connection and try again.")));
					request.send(form);
				});
			}

			async function startPanel(user) {
				state.user = user;
				loginPage.hidden = true;
				panel.hidden = false;
				document.querySelector("#current-user").textContent = user.username;
				try {
					const config = await api("/api/v1/panel/config");
					state.encryptionEnabled = config.encryption_enabled;
					document.querySelector("#encrypt-file").disabled = !state.encryptionEnabled;
					document.querySelector("#encryption-note").textContent = state.encryptionEnabled ? "AES-256-GCM encryption before upload." : "FILE_ENCRYPTION_KEY is not configured on the server.";
					await loadBuckets();
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			}

			const savedTheme = localStorage.getItem("panel-theme");
			if (savedTheme) document.documentElement.dataset.theme = savedTheme;
			document.querySelector("#theme-toggle").addEventListener("click", () => {
				const currentTheme = document.documentElement.dataset.theme || (window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light");
				const theme = currentTheme === "dark" ? "light" : "dark";
				document.documentElement.dataset.theme = theme;
				localStorage.setItem("panel-theme", theme);
			});
			document.querySelector("#toggle-sidebar").addEventListener("click", () => {
				document.body.classList.toggle("sidebar-open");
				updateSidebarToggle();
			});
			document.querySelector("#login-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const status = document.querySelector("#login-status");
				setStatus(status, "Signing in…");
				try {
					const form = new URLSearchParams(new FormData(event.currentTarget));
					const response = await fetch("/api/auth/login", { method: "POST", headers: { "Content-Type": "application/x-www-form-urlencoded" }, body: form });
					const payload = await response.json();
					if (!response.ok) throw new Error(payload.detail || "Sign in failed");
					state.token = payload.access_token;
					const user = await api("/api/auth/current_user");
					if (user.role !== "admin") throw new Error("An admin account is required.");
					await startPanel(user);
				} catch (error) {
					state.token = "";
					setStatus(status, error.message, true);
				}
			});
			document.querySelector("#logout").addEventListener("click", () => {
				state.token = "";
				state.user = null;
				state.bucket = "";
				state.prefix = "";
				state.selected.clear();
				panel.hidden = true;
				loginPage.hidden = false;
				document.querySelector("#password").value = "";
			});
			document.querySelector("#new-bucket-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const input = document.querySelector("#new-bucket-name");
				try {
					await api("/api/v1/panel/buckets", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ name: input.value }) });
					state.bucket = input.value;
					input.value = "";
					await loadBuckets();
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			});
			document.querySelector("#delete-bucket").addEventListener("click", async () => {
				document.querySelector("#bucket-settings").open = false;
				if (!window.confirm(`Delete empty bucket "${state.bucket}"? This cannot be undone.`)) return;
				try {
					await api(`/api/v1/panel/buckets/${encodeURIComponent(state.bucket)}`, { method: "DELETE" });
					state.bucket = "";
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), "Bucket deleted.");
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			});
			document.querySelector("#open-bucket-details").addEventListener("click", () => {
				document.querySelector("#bucket-settings").open = false;
				const bucket = state.buckets.find((item) => item.name === state.bucket);
				if (!bucket) return;
				document.querySelector("#detail-bucket-name").textContent = bucket.name;
				document.querySelector("#detail-bucket-owner").textContent = bucket.owner;
				document.querySelector("#detail-bucket-created").textContent = formatDate(bucket.created_at).full || "—";
				document.querySelector("#detail-bucket-size").textContent = `${formatSize(bucket.size)} used`;
				openDialog("bucket-details-dialog");
			});
			document.querySelector("#copy-bucket-name").addEventListener("click", async () => {
				document.querySelector("#bucket-settings").open = false;
				try {
					await copyText(state.bucket);
					setStatus(document.querySelector("#panel-status"), "Bucket name copied.");
				} catch {
					setStatus(document.querySelector("#panel-status"), "Could not access the clipboard.", true);
				}
			});
			document.querySelector("#refresh-bucket").addEventListener("click", async () => {
				document.querySelector("#bucket-settings").open = false;
				try {
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), "Bucket refreshed.");
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			});
			document.querySelector("#search-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				if (state.bucket) await loadObjects();
			});
			document.querySelector("#mobile-sort").addEventListener("change", (event) => {
				[state.sortKey, state.sortDirection] = event.currentTarget.value.split(":");
				state.sortDirection = Number(state.sortDirection);
				renderEntries();
			});
			for (const button of document.querySelectorAll(".sort-button")) {
				button.addEventListener("click", () => {
					if (state.sortKey === button.dataset.sort) state.sortDirection *= -1;
					else {
						state.sortKey = button.dataset.sort;
						state.sortDirection = state.sortKey === "updated_at" ? -1 : 1;
					}
					renderEntries();
				});
			}
			document.querySelector("#select-visible").addEventListener("change", (event) => {
				for (const entry of state.entries) {
					if (entry.kind !== "object") continue;
					if (event.currentTarget.checked) state.selected.add(entry.object.path);
					else state.selected.delete(entry.object.path);
				}
				renderEntries();
			});
			document.querySelector("#clear-selection").addEventListener("click", () => { state.selected.clear(); renderEntries(); });
			document.querySelector("#bulk-download").addEventListener("click", async () => {
				const paths = [...state.selected];
				for (const path of paths) await downloadObject(path);
			});
			document.querySelector("#bulk-move").addEventListener("click", openBulkMove);
			document.querySelector("#bulk-delete").addEventListener("click", async () => {
				const paths = [...state.selected];
				if (!paths.length || !window.confirm(`Delete ${paths.length} selected objects? This cannot be undone.`)) return;
				try {
					for (const path of paths) await api(objectUrl(state.bucket, path), { method: "DELETE" });
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), `${paths.length} objects deleted.`);
				} catch (error) {
					setStatus(document.querySelector("#panel-status"), error.message, true);
				}
			});
			document.querySelector("#open-upload").addEventListener("click", () => openUploadDialog());
			document.querySelector("#choose-files").addEventListener("click", () => {
				openUploadDialog();
				document.querySelector("#object-file").click();
			});
			document.querySelector("#open-folder").addEventListener("click", () => {
				document.querySelector("#folder-name").value = "";
				setStatus(document.querySelector("#folder-status"), "");
				openDialog("folder-dialog");
			});
			for (const button of document.querySelectorAll("[data-close]")) button.addEventListener("click", () => document.querySelector(`#${button.dataset.close}`).close());
			document.querySelector("#object-file").addEventListener("change", (event) => {
				const files = event.currentTarget.files;
				const key = document.querySelector("#object-key");
				key.disabled = files.length > 1;
				if (files.length === 1 && (!key.value || key.value === state.prefix)) key.value = `${state.prefix}${files[0].name}`;
				if (files.length > 1) key.value = state.prefix;
			});
			document.querySelector("#upload-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const files = [...document.querySelector("#object-file").files];
				if (!files.length) return;
				const inputKey = document.querySelector("#object-key").value;
				const status = document.querySelector("#upload-status");
				const progress = document.querySelector("#upload-progress");
				const progressBar = document.querySelector("#upload-progress-bar");
				const progressLabel = document.querySelector("#upload-progress-label");
				const button = document.querySelector("#submit-upload");
				const encrypted = document.querySelector("#encrypt-file").checked;
				progress.hidden = false;
				button.disabled = true;
				setStatus(status, `Uploading ${files.length} ${files.length === 1 ? "file" : "files"}…`);
				try {
					for (const [index, file] of files.entries()) {
						const path = files.length === 1 ? inputKey : `${state.prefix}${file.name}`;
						progressLabel.textContent = `Uploading ${index + 1} of ${files.length}: ${file.name}`;
						await uploadFile(file, path, encrypted, (fraction) => { progressBar.value = ((index + fraction) / files.length) * 100; });
						progressBar.value = ((index + 1) / files.length) * 100;
					}
					document.querySelector("#upload-dialog").close();
					event.currentTarget.reset();
					document.querySelector("#object-key").disabled = false;
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), `${files.length} ${files.length === 1 ? "object" : "objects"} uploaded.`);
				} catch (error) {
					setStatus(status, error.message, true);
				} finally {
					button.disabled = false;
				}
			});
			document.querySelector("#folder-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const status = document.querySelector("#folder-status");
				const name = document.querySelector("#folder-name").value.trim().replace(/^\/+|\/+$/g, "");
				if (!name || name.includes("//")) {
					setStatus(status, "Enter a valid folder name.", true);
					return;
				}
				try {
					await api("/api/v1/panel/folders", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ bucket_name: state.bucket, path: `${state.prefix}${name}` }) });
					document.querySelector("#folder-dialog").close();
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), "Folder created.");
				} catch (error) {
					setStatus(status, error.message, true);
				}
			});
			document.querySelector("#add-metadata").addEventListener("click", () => addPairRow(document.querySelector("#object-metadata"), "Metadata").focus());
			document.querySelector("#add-tag").addEventListener("click", () => addPairRow(document.querySelector("#object-tags"), "Tag").focus());
			document.querySelector("#properties-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const status = document.querySelector("#properties-status");
				try {
					const metadata = collectPairs(document.querySelector("#object-metadata"), "Metadata");
					const tags = collectPairs(document.querySelector("#object-tags"), "Tags", 10);
					await api(objectUrl(state.bucket, state.object.path), { method: "PATCH", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ public_read: document.querySelector("#object-access").value === "public-read", metadata, tags }) });
					document.querySelector("#properties-dialog").close();
					await loadObjects();
					setStatus(document.querySelector("#panel-status"), "Object properties updated.");
				} catch (error) {
					setStatus(status, error.message, true);
				}
			});
			document.querySelector("#transfer-form").addEventListener("submit", async (event) => {
				event.preventDefault();
				const status = document.querySelector("#transfer-status");
				const destination = document.querySelector("#destination-key").value;
				if (!destination.trim()) {
					setStatus(status, "Enter a destination.", true);
					return;
				}
				const destinationBucket = document.querySelector("#destination-bucket").value;
				try {
					if (state.transferMode === "batch-move") {
						const prefix = destination.endsWith("/") || !destination ? destination : `${destination}/`;
						for (const object of state.transferObjects) {
							const name = object.path.split("/").pop();
							await api("/api/v1/panel/objects/move", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source_bucket: state.bucket, source_path: object.path, destination_bucket: destinationBucket, destination_path: `${prefix}${name}` }) });
						}
					} else {
						await api(`/api/v1/panel/objects/${state.transferMode}`, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ source_bucket: state.bucket, source_path: state.object.path, destination_bucket: destinationBucket, destination_path: destination }) });
					}
					document.querySelector("#transfer-dialog").close();
					const movedCount = state.transferObjects.length;
					await loadBuckets();
					setStatus(document.querySelector("#panel-status"), state.transferMode === "batch-move" ? `${movedCount} objects moved.` : `Object ${state.transferMode === "copy" ? "copied" : "moved"}.`);
				} catch (error) {
					setStatus(status, error.message, true);
				}
			});
			const mainContent = document.querySelector("#main-content");
			for (const eventName of ["dragenter", "dragover"]) mainContent.addEventListener(eventName, (event) => {
				if (!state.bucket || ![...event.dataTransfer.types].includes("Files")) return;
				event.preventDefault();
				document.querySelector("#drop-zone").classList.add("drag-active");
			});
			for (const eventName of ["dragleave", "drop"]) mainContent.addEventListener(eventName, (event) => {
				document.querySelector("#drop-zone").classList.remove("drag-active");
				if (eventName === "dragleave" || !state.bucket || !event.dataTransfer.files.length) return;
				event.preventDefault();
				openUploadDialog(event.dataTransfer.files);
			});
			renderIcons();
