// Recipe Management System - frontend (plain JavaScript, no framework)

const PAGE_SIZE = 24;
const state = { offset: 0, total: 0, search: "", category: "", maxCalories: "", minProtein: "", sort: "newest" };
let editingId = null;
const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const SLOTS = ["Breakfast", "Lunch", "Dinner", "Snack"];

const $ = (sel) => document.querySelector(sel);

function esc(value) {
  return String(value ?? "").replace(/[&<>"']/g, (c) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;",
  }[c]));
}

async function api(path, options = {}) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...options,
  });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    let msg = body.detail || `Request failed (HTTP ${res.status})`;
    if (Array.isArray(msg)) msg = msg.map((d) => `${d.loc?.slice(-1)[0]}: ${d.msg}`).join("; ");
    throw new Error(msg);
  }
  return body;
}

const round = (n) => Math.round(Number(n) || 0);

// ---------- routing ----------

function route() {
  const hash = location.hash.replace("#", "") || "recipes";
  document.querySelectorAll(".view").forEach((v) => v.classList.add("hidden"));
  document.querySelectorAll("[data-nav]").forEach((a) =>
    a.classList.toggle("active", hash === a.dataset.nav));

  const match = hash.match(/^recipe-(\d+)$/);
  const editMatch = hash.match(/^edit-(\d+)$/);
  if (!editMatch && editingId !== null) resetAddForm();
  if (match) {
    $("#view-detail").classList.remove("hidden");
    showDetail(Number(match[1]));
  } else if (editMatch) {
    $("#view-add").classList.remove("hidden");
    startEdit(Number(editMatch[1]));
  } else if (hash === "favorites") {
    $("#view-favorites").classList.remove("hidden");
    loadFavorites();
  } else if (hash === "plan") {
    $("#view-plan").classList.remove("hidden");
    loadPlan();
  } else if (hash === "add" || hash === "ai") {
    $(`#view-${hash}`).classList.remove("hidden");
  } else {
    $("#view-recipes").classList.remove("hidden");
  }
  window.scrollTo(0, 0);
}
window.addEventListener("hashchange", route);

// ---------- recipe list ----------

function recipeImage(recipe) {
  const fallback = recipe.representative_image || "/static/food/kitchen.jpg";
  const alt = recipe.image_url ? recipe.title : "Illustrative image for " + recipe.title;
  return `<img class="recipe-photo" src="${esc(recipe.image_url || fallback)}" alt="${esc(alt)}"
    data-fallback="${esc(fallback)}" loading="lazy">`;
}

document.addEventListener("error", event => {
  const img = event.target;
  if (img instanceof HTMLImageElement && img.dataset.fallback) {
    const fallback = img.dataset.fallback;
    delete img.dataset.fallback;
    if (img.getAttribute("src") !== fallback) {
      img.alt = "Representative food image";
      img.src = fallback;
    }
  }
}, true);

function cardHtml(r) {
  const img = recipeImage(r);
  const n = r.nutrition;
  const kcal = n?.matched_count
    ? `${n.status === "partial" ? "Partial estimate: " : ""}${round(n.calories)} kcal per serving`
    : "Nutrition unavailable";
  const origin = [r.cuisine, r.meal_type].filter(Boolean).join(" ");
  return `<div class="card-wrap"><a class="card" href="#recipe-${r.id}">
      ${img}
      <h3>${esc(r.title)}</h3>
      <p class="meta">${esc(origin || (r.source === "demo" ? "Demo recipe" : "Own recipe"))}</p>
      <p class="meta">${kcal}</p>
      ${pantryHtml(r)}
      <span class="tag" data-cat="${esc(r.category)}">${esc(r.category)}</span>
      ${r.source === "ai" ? '<span class="tag ai">AI suggestion</span>' : ""}
    </a>${favButtonHtml(r)}</div>`;
}

const FAV_KEY = "favoriteRecipes";

function getFavorites() {
  try {
    const ids = JSON.parse(localStorage.getItem(FAV_KEY) || "[]");
    return Array.isArray(ids) ? ids.filter(Number.isInteger) : [];
  } catch { return []; }
}

function saveFavorites(ids) {
  try { localStorage.setItem(FAV_KEY, JSON.stringify(ids)); } catch {}
}

const isFavorite = (id) => getFavorites().includes(id);

function setFavorite(id, on) {
  const ids = getFavorites().filter((x) => x !== id);
  saveFavorites(on ? [id, ...ids] : ids);
}

function favButtonHtml(r) {
  const on = isFavorite(r.id);
  return `<button type="button" class="fav-btn${on ? " on" : ""}" data-fav="${r.id}" aria-pressed="${on}"
    aria-label="${on ? "Remove from" : "Add to"} favorites: ${esc(r.title)}" title="${on ? "Remove from favorites" : "Add to favorites"}">${on ? "♥" : "♡"}</button>`;
}

function refreshFavButtons(id) {
  const on = isFavorite(id);
  document.querySelectorAll(`[data-fav="${id}"]`).forEach((btn) => {
    btn.classList.toggle("on", on);
    btn.setAttribute("aria-pressed", on);
    btn.title = on ? "Remove from favorites" : "Add to favorites";
    if (btn.classList.contains("fav-btn")) {
      btn.textContent = on ? "♥" : "♡";
      btn.setAttribute("aria-label", btn.getAttribute("aria-label").replace(/^(Add to|Remove from)/, on ? "Remove from" : "Add to"));
    } else {
      btn.textContent = on ? "♥ In favorites" : "♡ Add to favorites";
    }
  });
}

document.addEventListener("click", (e) => {
  const btn = e.target.closest("[data-fav]");
  if (!btn) return;
  e.preventDefault();
  const id = Number(btn.dataset.fav);
  setFavorite(id, !isFavorite(id));
  refreshFavButtons(id);
  if (!$("#view-favorites").classList.contains("hidden")) loadFavorites();
});

async function loadFavorites() {
  const ids = getFavorites();
  const grid = $("#favoriteGrid");
  if (!ids.length) {
    grid.innerHTML = "";
    $("#favInfo").innerHTML = 'No favorites yet. Use the ♡ on a recipe to save it here. <a href="#recipes">Browse recipes</a>';
    return;
  }
  $("#favInfo").textContent = "Loading...";
  const results = await Promise.all(ids.map((id) =>
    api(`/api/recipes/${id}`).catch((err) => (err.message === "Recipe not found." ? null : undefined))));
  const missing = ids.filter((id, i) => results[i] === null);
  if (missing.length) saveFavorites(ids.filter((id) => !missing.includes(id)));
  const found = results.filter(Boolean);
  grid.innerHTML = found.map(cardHtml).join("");
  const failed = results.filter((r) => r === undefined).length;
  $("#favInfo").textContent = `${found.length} favorite recipe${found.length === 1 ? "" : "s"}`
    + (failed ? `. ${failed} could not be loaded, try again later.` : "");
}

async function loadRecipes(append = false) {
  if (!append) state.offset = 0;
  const params = new URLSearchParams({ limit: PAGE_SIZE, offset: state.offset });
  if (state.search) params.set("search", state.search);
  if (state.category) params.set("category", state.category);
  if (state.maxCalories !== "") params.set("max_calories", state.maxCalories);
  if (state.minProtein !== "") params.set("min_protein", state.minProtein);
  if (state.sort !== "newest") params.set("sort_by", state.sort);
  $("#clearFiltersBtn").classList.toggle("hidden", !hasFilters());
  try {
    const data = await api(`/api/recipes?${params}`);
    state.total = data.total;
    const html = data.items.map(cardHtml).join("");
    $("#recipeGrid").innerHTML = append ? $("#recipeGrid").innerHTML + html : html;
    state.offset += data.items.length;
    $("#loadMoreBtn").classList.toggle("hidden", state.offset >= state.total);
    if (data.total === 0) {
      $("#listInfo").innerHTML = state.search || hasFilters()
        ? "No recipes match this search."
        : 'No recipes yet. Run <code>python import_recipes.py</code> or <a href="#add">add one</a>.';
    } else {
      $("#listInfo").textContent = `${data.total} recipe${data.total === 1 ? "" : "s"}`;
    }
  } catch (e) {
    $("#listInfo").textContent = `Could not load recipes: ${e.message}`;
  }
}

async function loadCategories() {
  try {
    const cats = await api("/api/categories");
    $("#categorySelect").innerHTML = '<option value="">All categories</option>' +
      cats.map((c) => `<option value="${esc(c.category)}">${esc(c.category)} (${c.count})</option>`).join("");
    $("#categorySelect").value = state.category;
  } catch { /* the list still works without the filter */ }
}

let searchTimer;
$("#searchInput").addEventListener("input", (e) => {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => { state.search = e.target.value.trim(); loadRecipes(); }, 300);
});
$("#categorySelect").addEventListener("change", (e) => { state.category = e.target.value; loadRecipes(); });
$("#loadMoreBtn").addEventListener("click", () => loadRecipes(true));

function hasFilters() {
  return Boolean(state.category || state.maxCalories !== "" || state.minProtein !== "" || state.sort !== "newest");
}

let filterTimer;
for (const [id, key] of [["#maxCalories", "maxCalories"], ["#minProtein", "minProtein"]]) {
  $(id).addEventListener("input", (e) => {
    clearTimeout(filterTimer);
    filterTimer = setTimeout(() => {
      const value = e.target.value.trim();
      state[key] = value === "" || Number(value) < 0 ? "" : value;
      loadRecipes();
    }, 400);
  });
}
$("#sortSelect").addEventListener("change", (e) => { state.sort = e.target.value; loadRecipes(); });
$("#clearFiltersBtn").addEventListener("click", () => {
  Object.assign(state, { category: "", maxCalories: "", minProtein: "", sort: "newest" });
  $("#categorySelect").value = "";
  $("#maxCalories").value = "";
  $("#minProtein").value = "";
  $("#sortSelect").value = "newest";
  loadRecipes();
});

// ---------- shared pieces ----------

function nutritionHtml(n, servings, estimated = false) {
  if (!n?.matched_count) {
    return '<p class="warn">Nutrition unavailable. No ingredient had both a measured amount and a USDA match.</p>';
  }
  const items = [
    ["calories", "kcal"], ["protein_g", "g protein"], ["carbs_g", "g carbs"], ["fat_g", "g fat"], ["fiber_g", "g fiber"],
  ];
  const notice = n.status === "partial"
    ? '<p class="warn">Partial nutrition: only the matched, measured ingredients are included.</p>' : "";
  return `${notice}<div class="nutri">${items.map(([k, label]) =>
      `<div><div class="v">${round(n[k])}</div><div class="k">${label}</div></div>`).join("")}</div>
    <p class="muted" style="font-size:.85rem">Per serving (${servings} servings${estimated
      ? ", estimated from the total weight because the source does not state it" : ""}).
      ${n.matched_count} of ${n.ingredient_count} ingredients included in the estimate.</p>`;
}

function ingredientTable(ings) {
  const rows = ings.map((i) => `<tr class="${i.fdc_id ? "" : "unmatched"}">
      <td>${esc(i.name)}${i.usda_description ? `<span class="src">USDA ${esc(i.fdc_id)}: ${esc(i.usda_description)}</span>`
        : '<span class="src">No USDA match</span>'}</td>
      <td>${esc(i.amount)}</td>
      <td class="num">${i.grams ? `${round(i.grams)} g` : "-"}</td>
      <td class="num">${i.fdc_id && i.grams ? round(i.calories) : "-"}</td>
    </tr>`).join("");
  return `<div class="table-wrap"><table>
      <thead><tr><th>Ingredient</th><th>Amount</th><th class="num">Weight</th><th class="num">kcal (total)</th></tr></thead>
      <tbody>${rows}</tbody></table></div>`;
}

function stepsHtml(text) {
  const steps = String(text || "").split(/\n+/).map((s) => s.replace(/^\s*(step\s*)?\d+[.)]\s*/i, "").trim()).filter(Boolean);
  return `<ol class="steps">${steps.map((s) => `<li>${esc(s)}</li>`).join("")}</ol>`;
}

// ---------- detail ----------

async function showDetail(id) {
  const view = $("#view-detail");
  view.innerHTML = '<p class="muted">Loading...</p>';
  try {
    const r = await api(`/api/recipes/${id}`);
    const sourceText = { demo: "Presentation recipe", themealdb: "Imported from TheMealDB", ai: "Suggested by AI (Gemini)", user: "Added by a user" }[r.source];
    view.innerHTML = `
      <a class="back" href="#recipes">Back to recipes</a>
      <div class="detail-head">
        ${recipeImage(r)}
        <div>
          <h1>${esc(r.title)}</h1>
          <p class="muted">${esc(r.description || "")}</p>
          <p class="meta">${esc(sourceText)}${r.prep_time_min ? `. ${r.prep_time_min} minutes` : ""}.</p>
          <span class="tag" data-cat="${esc(r.category)}">${esc(r.category)}</span>
          ${nutritionHtml(r.nutrition, r.servings, r.servings_estimated)}
          <div class="actions">
            <button class="btn btn-quiet fav-detail${isFavorite(r.id) ? " on" : ""}" data-fav="${r.id}" aria-pressed="${isFavorite(r.id)}">${isFavorite(r.id) ? "♥ In favorites" : "♡ Add to favorites"}</button>
            <a class="btn btn-quiet" href="#edit-${r.id}">Edit recipe</a>
            <button class="btn btn-quiet" id="recalcBtn">Recalculate nutrition</button>
            <button class="btn btn-danger" id="deleteBtn">Delete recipe</button>
          </div>
          <p id="detailMsg" class="muted" role="status"></p>
          <form id="planForm" class="plan-form">
            <h3>Add to meal plan</h3>
            <div class="row">
              <label>Day <select name="day">${DAYS.map((d) => `<option>${d}</option>`).join("")}</select></label>
              <label>Meal <select name="meal_slot">${SLOTS.map((s) => `<option>${s}</option>`).join("")}</select></label>
              <label>Servings <input name="servings" type="number" min="1" max="20" value="1" required></label>
            </div>
            <div class="actions"><button type="submit" class="btn btn-primary">Add to plan</button></div>
            <p id="planMsg" class="muted" role="status"></p>
          </form>
        </div>
      </div>
      <h2>Ingredients</h2>
      ${ingredientTable(r.ingredients)}
      <h2>Method</h2>
      ${stepsHtml(r.instructions)}`;

    $("#recalcBtn").onclick = async () => {
      $("#detailMsg").textContent = "Recalculating...";
      try {
        const res = await api(`/api/recipes/${id}/recalculate`, { method: "POST" });
        await showDetail(id);
        if (res.warnings.length) $("#detailMsg").textContent = res.warnings.join(" ");
      } catch (e) { $("#detailMsg").textContent = e.message; }
    };
    $("#planForm").onsubmit = async (e) => {
      e.preventDefault();
      const f = new FormData(e.target);
      try {
        const entry = await api("/api/meal-plan", { method: "POST", body: JSON.stringify({
          day: f.get("day"), meal_slot: f.get("meal_slot"), recipe_id: id, servings: Number(f.get("servings")) || 1,
        }) });
        $("#planMsg").innerHTML = `Added to ${esc(entry.day)} ${esc(entry.meal_slot.toLowerCase())}. <a href="#plan">Open the meal plan</a>`;
      } catch (err) { $("#planMsg").textContent = err.message; }
    };
    $("#deleteBtn").onclick = async () => {
      if (!confirm(`Delete "${r.title}"? This cannot be undone.`)) return;
      await api(`/api/recipes/${id}`, { method: "DELETE" });
      setFavorite(id, false);
      location.hash = "recipes";
      loadRecipes(); loadCategories(); loadIngredients();
    };
  } catch (e) {
    view.innerHTML = `<a class="back" href="#recipes">Back to recipes</a><p class="error">${esc(e.message)}</p>`;
  }
}

// ---------- add recipe ----------

let catalog = [];
async function loadIngredients() {
  try {
    catalog = await api("/api/ingredients");
    document.querySelectorAll("#aiIngredients, #addIngredient, #haveIngredients").forEach(input => {
      if (input === document.activeElement) input.dispatchEvent(new Event("input"));
    });
  } catch { /* Custom ingredients can still be added. */ }
}

const fold = value => value.trim().toLowerCase().normalize("NFD").replace(/[\u0300-\u036f]/g, "").replace(/ı/g, "i");

// The catalog supplies canonical names even when a Turkish alias is selected.
const ingredientIcons = new Map([
  ["🍗", "chicken|chicken breast|chicken thigh|chicken thighs|chicken stock|tavuk"],
  ["🍚", "rice|basmati rice|pirinc"], ["🍅", "tomato|tomato puree|chopped tomatoes|tinned tomatoes|domates"],
  ["🥚", "egg|egg white|egg yolks|yumurta"], ["🧅", "onion|red onion|spring onions|sogan"],
  ["🧄", "garlic|sarimsak"], ["🥔", "potato|patates"], ["🥕", "carrot|havuc"],
  ["🍄", "mushroom|mantar"], ["🍆", "eggplant|patlican"], ["🫑", "bell pepper|red pepper|green pepper|biber"],
  ["🌶️", "chili|chili peppers|chili powder|chili flakes|cayenne pepper|paprika"],
  ["🧀", "cheese|cheddar cheese|mozzarella|parmesan|parmesan cheese|peynir"],
  ["🥛", "milk|sut"], ["🧈", "butter|unsalted butter|tereyagi"], ["🧂", "salt|sea salt|tuz"],
  ["🫒", "olive oil|zeytinyagi"], ["💧", "water|su"], ["🍝", "pasta|spaghetti|penne rigate|makarna"],
  ["🥩", "beef|ground beef|minced beef|lamb"], ["🍞", "bread"], ["🌾", "flour|plain flour|self-raising flour"],
  ["🍋", "lemon|lemon juice"], ["🍯", "honey"], ["🫘", "lentil|chickpeas|kidney beans"],
  ["🫚", "ginger"], ["🌿", "parsley|cilantro|coriander|oregano"],
].flatMap(([icon, names]) => names.split("|").map(name => [name, icon])));

function appendIngredientLabel(element, name, text = name) {
  const icon = ingredientIcons.get(fold(name));
  if (icon) {
    const span = document.createElement("span");
    span.className = "ingredient-icon";
    span.setAttribute("aria-hidden", "true");
    span.textContent = icon;
    element.append(span);
  }
  element.append(document.createTextNode(text));
}

function setupPicker(input, menu, selected, add) {
  function choose(name) {
    if (!selected().some(item => fold(item) === fold(name))) add(name);
    input.value = "";
    menu.replaceChildren();
    input.focus();
  }
  function render() {
    menu.replaceChildren();
    const query = fold(input.value);
    if (!query) return;
    const taken = new Set(selected().map(fold));
    const matches = catalog.filter(item =>
      [item.name, ...item.aliases].some(word => fold(word).startsWith(query)));
    const exact = matches.find(item => [item.name, ...item.aliases].some(word => fold(word) === query));
    const options = matches.filter(item => !taken.has(fold(item.name))).slice(0, 8)
      .map(item => [item.name, item.name]);
    if (!exact && !taken.has(query)) options.push([input.value.trim(), 'Add “' + input.value.trim() + '”']);
    for (const [name, label] of options) {
      const button = document.createElement("button");
      button.type = "button";
      appendIngredientLabel(button, name, label);
      button.onclick = () => choose(name);
      menu.append(button);
    }
  }
  input.addEventListener("input", render);
  input.addEventListener("focus", render);
  input.addEventListener("keydown", e => {
    if (e.key === "Escape") menu.replaceChildren();
    if (e.key === "ArrowDown" && menu.firstChild) {
      e.preventDefault(); menu.firstChild.focus();
    } else if (e.key === "Enter" && input.value.trim()) {
      e.preventDefault(); menu.firstChild?.click();
    }
  });
  document.addEventListener("focusin", e => {
    if (e.target !== input && !menu.contains(e.target)) menu.replaceChildren();
  });
  menu.addEventListener("keydown", e => {
    if (e.key === "Escape") { input.focus(); menu.replaceChildren(); }
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      const next = e.key === "ArrowDown" ? e.target.nextElementSibling : e.target.previousElementSibling;
      (next || input).focus();
    }
  });
}

function selectedNames(container) {
  return [...container.children].map(row => row.dataset.name);
}

function addSelected(container, name, withAmount, input) {
  const row = document.createElement("div");
  row.className = withAmount ? "ing-row" : "ingredient-chip";
  row.dataset.name = name;
  const label = document.createElement("span");
  appendIngredientLabel(label, name);
  row.append(label);
  if (withAmount) {
    const amount = document.createElement("input");
    amount.placeholder = "Amount, e.g. 150 g";
    amount.setAttribute("aria-label", "Amount of " + name);
    row.append(amount);
  }
  const remove = document.createElement("button");
  remove.type = "button";
  remove.className = "btn btn-x";
  remove.textContent = "×";
  remove.setAttribute("aria-label", "Remove " + name);
  remove.onclick = () => {
    row.remove();
    input?.focus();
  };
  row.append(remove);
  container.append(row);
}

function readForm() {
  const f = new FormData($("#addForm"));
  const ingredients = [...document.querySelectorAll("#ingredientRows .ing-row")].map((row) => {
    const a = row.querySelector("input");
    return { name: row.dataset.name, amount: a.value.trim() };
  }).filter((i) => i.name);
  const num = (v) => (v === "" || v === null ? null : Number(v));
  return {
    title: f.get("title").trim(),
    description: f.get("description").trim(),
    servings: num(f.get("servings")) || 1,
    prep_time_min: num(f.get("prep_time_min")),
    meal_type: f.get("meal_type").trim(),
    image_url: f.get("image_url").trim() || null,
    instructions: f.get("instructions").trim(),
    ingredients,
  };
}

function showAddError(msg) {
  $("#addError").textContent = msg;
  $("#addError").classList.toggle("hidden", !msg);
}

function setEditMode(on) {
  $("#addTitle").textContent = on ? "Edit recipe" : "Add a recipe";
  $("#saveBtn").textContent = on ? "Save changes" : "Save recipe";
  $("#cancelEdit").classList.toggle("hidden", !on);
  $("#cancelEdit").href = on ? `#recipe-${editingId}` : "#recipes";
}

function resetAddForm() {
  editingId = null;
  $("#addForm").reset();
  $("#ingredientRows").innerHTML = "";
  $("#previewBox").classList.add("hidden");
  showAddError("");
  setEditMode(false);
}

async function startEdit(id) {
  resetAddForm();
  editingId = id;
  setEditMode(true);
  try {
    const r = await api(`/api/recipes/${id}`);
    if (editingId !== id) return;
    const form = $("#addForm");
    for (const field of ["title", "description", "servings", "prep_time_min", "meal_type", "image_url", "instructions"]) {
      form.elements[field].value = r[field] ?? "";
    }
    for (const ing of r.ingredients) {
      addSelected($("#ingredientRows"), ing.name, true, $("#addIngredient"));
      $("#ingredientRows").lastChild.querySelector("input").value = ing.amount || "";
    }
  } catch (e) { showAddError(e.message); }
}


$("#previewBtn").onclick = async () => {
  if ($("#addIngredient").value.trim()) return showAddError("Select the ingredient or clear the search field first.");
  const data = readForm();
  if (!data.ingredients.length) return showAddError("Add at least one ingredient first.");
  showAddError("");
  const box = $("#previewBox");
  box.classList.remove("hidden");
  box.innerHTML = '<p class="muted">Looking up ingredients in USDA FoodData Central...</p>';
  try {
    const res = await api("/api/nutrition/preview", {
      method: "POST", body: JSON.stringify({ servings: data.servings, ingredients: data.ingredients }),
    });
    box.innerHTML = `<div class="panel"><h3>Nutrition check</h3>
      ${nutritionHtml({ ...res, ...res.per_serving }, data.servings)}
      <p>Category: <span class="tag" data-cat="${esc(res.category)}">${esc(res.category)}</span></p>
      ${ingredientTable(res.ingredients)}
      ${res.warnings.map((w) => `<p class="warn">${esc(w)}</p>`).join("")}</div>`;
  } catch (e) { box.innerHTML = `<p class="error">${esc(e.message)}</p>`; }
};

$("#addForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  if ($("#addIngredient").value.trim()) return showAddError("Select the ingredient or clear the search field first.");
  const data = readForm();
  if (data.title.length < 2) return showAddError("Give the recipe a title.");
  if (!data.ingredients.length) return showAddError("Add at least one ingredient.");
  if (data.instructions.length < 5) return showAddError("Write the instructions.");
  showAddError("");
  const btn = $("#saveBtn");
  const label = btn.textContent;
  btn.disabled = true; btn.textContent = "Saving...";
  try {
    const res = editingId !== null
      ? await api(`/api/recipes/${editingId}`, { method: "PUT", body: JSON.stringify(data) })
      : await api("/api/recipes", { method: "POST", body: JSON.stringify(data) });
    resetAddForm();
    loadRecipes(); loadCategories(); loadIngredients();
    location.hash = `recipe-${res.id}`;
  } catch (err) {
    showAddError(err.message);
    btn.textContent = label;
  }
  btn.disabled = false;
});

// ---------- AI suggestion ----------

let lastAiRecipe = null;

function pantryHtml(recipe) {
  if (!Array.isArray(recipe.missing_ingredients)) return "";
  if (!recipe.missing_ingredients.length) return '<p class="meta">You have all listed ingredients.</p>';
  return `<p class="missing-ingredients">Missing: ${recipe.missing_ingredients.map(esc).join(", ")}</p>`;
}

function aiRecipeHtml(r) {
  const n = r.nutrition;
  return `<div class="panel">
    ${recipeImage(r)}
    <span class="tag ai">New idea from AI</span>
    <h3 style="margin-top:.5rem">${esc(r.title)}</h3>
    <p class="muted">${esc(r.description)}</p>
    ${pantryHtml(r)}
    ${nutritionHtml({ ...n, ...n.per_serving }, r.servings)}
    <p>Category: <span class="tag" data-cat="${esc(n.category)}">${esc(n.category)}</span></p>
    ${ingredientTable(n.ingredients)}
    ${stepsHtml(r.instructions)}
    <div class="actions"><button class="btn btn-primary" id="saveAiBtn">Save to recipes</button></div>
  </div>`;
}

$("#aiForm").addEventListener("submit", async (e) => {
  e.preventDefault();
  const ingredients = selectedNames($("#aiSelected"));
  if (!ingredients.length || $("#aiIngredients").value.trim()) {
    $("#aiStatus").textContent = "Select an ingredient from the suggestions first.";
    $("#aiIngredients").focus(); return;
  }
  const body = JSON.stringify({ ingredients, notes: $("#aiNotes").value });
  const btn = $("#aiBtn"); btn.disabled = true;
  $("#aiResult").innerHTML = '<div id="aiBox"></div><h2>From the collection</h2><div id="matchBox"><p class="muted">Searching...</p></div>';

  // 1) stored recipes: fast, shown right away
  api("/api/ai/matches", { method: "POST", body }).then((matches) => {
    $("#matchBox").innerHTML = matches.length
      ? `<div class="grid">${matches.map(cardHtml).join("")}</div>`
      : '<p class="muted">No stored recipe uses these ingredients.</p>';
  }).catch((err) => { $("#matchBox").innerHTML = `<p class="error">${esc(err.message)}</p>`; });

  // 2) Gemini: can be slow, show a running timer and give up after 3 minutes
  const started = Date.now();
  const tick = () => { $("#aiStatus").textContent = `Asking Gemini... ${Math.round((Date.now() - started) / 1000)} s`; };
  tick();
  const timer = setInterval(tick, 1000);
  const controller = new AbortController();
  const abort = setTimeout(() => controller.abort(), 180000);
  try {
    const res = await api("/api/ai/suggest", { method: "POST", body, signal: controller.signal });
    if (res.ai_recipe) {
      lastAiRecipe = res.ai_recipe;
      $("#aiBox").innerHTML = aiRecipeHtml(res.ai_recipe);
      $("#aiStatus").textContent = `Done in ${Math.round((Date.now() - started) / 1000)} s.`;
      $("#saveAiBtn").onclick = async () => {
        const saveBtn = $("#saveAiBtn"); saveBtn.disabled = true;
        const r = lastAiRecipe;
        try {
          const saved = await api("/api/ai/save", { method: "POST", body: JSON.stringify({
            title: r.title, description: r.description, instructions: r.instructions, servings: r.servings,
            prep_time_min: r.prep_time_min, ingredients: r.ingredients,
          }) });
          loadRecipes(); loadCategories(); loadIngredients();
          location.hash = `recipe-${saved.id}`;
        } catch (err) { saveBtn.disabled = false; $("#aiStatus").textContent = err.message; }
      };
    } else {
      $("#aiStatus").textContent = "";
      $("#aiBox").innerHTML = `<p class="warn">${esc(res.ai_error)}</p>`;
    }
  } catch (err) {
    $("#aiStatus").textContent = "";
    $("#aiBox").innerHTML = `<p class="warn">${err.name === "AbortError"
      ? "No answer from Gemini after 3 minutes. Please try again." : esc(err.message)}</p>`;
  }
  clearInterval(timer); clearTimeout(abort);
  btn.disabled = false;
});


function totalsHtml(t) {
  return `<span>${round(t.calories)} kcal</span><span>${round(t.protein_g)} g protein</span>
    <span>${round(t.carbs_g)} g carbs</span><span>${round(t.fat_g)} g fat</span>`;
}

function planEntryHtml(e) {
  const kcal = e.nutrition.calories === null ? "no nutrition data" : `${round(e.nutrition.calories)} kcal`;
  return `<li>
      <span class="slot">${esc(e.meal_slot)}</span>
      <a href="#recipe-${e.recipe_id}">${esc(e.recipe_title)}</a>
      <span class="meta">${e.servings} serving${e.servings === 1 ? "" : "s"}, ${kcal}</span>
      <button type="button" class="btn btn-x" data-entry="${e.id}" aria-label="Remove ${esc(e.recipe_title)} from ${esc(e.day)}">×</button>
    </li>`;
}

async function loadPlan() {
  const box = $("#planWeek");
  box.innerHTML = '<p class="muted">Loading...</p>';
  try {
    const plan = await api("/api/meal-plan");
    $("#clearPlanBtn").classList.toggle("hidden", plan.total_meals === 0);
    const week = plan.total_meals
      ? `<div class="week-totals"><strong>This week:</strong> ${plan.total_meals} meal${plan.total_meals === 1 ? "" : "s"} ${totalsHtml(plan.weekly_totals)}</div>`
      : '<p class="muted">The plan is empty. Open a recipe and use "Add to meal plan".</p>';
    const days = DAYS.map((day) => {
      const section = plan.days[day];
      const body = section
        ? `<ul class="plan-list">${section.entries.map(planEntryHtml).join("")}</ul>
           <p class="day-totals">${totalsHtml(section.daily_totals)}</p>`
        : '<p class="muted">Nothing planned</p>';
      return `<div class="day"><h3>${day}</h3>${body}</div>`;
    }).join("");
    box.innerHTML = `${week}<div class="week">${days}</div>`;
  } catch (e) {
    box.innerHTML = `<p class="error">${esc(e.message)}</p>`;
  }
}

$("#planWeek").addEventListener("click", async (e) => {
  const button = e.target.closest("[data-entry]");
  if (!button) return;
  button.disabled = true;
  try {
    await api(`/api/meal-plan/${button.dataset.entry}`, { method: "DELETE" });
    loadPlan();
  } catch (err) { button.disabled = false; alert(err.message); }
});

$("#clearPlanBtn").addEventListener("click", async () => {
  if (!confirm("Remove every meal from the plan?")) return;
  try {
    await api("/api/meal-plan", { method: "DELETE" });
    $("#shoppingResult").innerHTML = "";
    loadPlan();
  } catch (err) { alert(err.message); }
});

function haveQuery() {
  const have = selectedNames($("#haveSelected"));
  return have.length ? `&have=${encodeURIComponent(have.join(","))}` : "";
}

$("#shoppingTxt").addEventListener("click", (e) => {
  e.currentTarget.href = `/api/meal-plan/shopping-list?format=txt${haveQuery()}`;
});

$("#shoppingBtn").addEventListener("click", async () => {
  const box = $("#shoppingResult");
  box.innerHTML = '<p class="muted">Collecting ingredients...</p>';
  try {
    const list = await api(`/api/meal-plan/shopping-list?format=json${haveQuery()}`);
    if (!list.total_planned_meals) {
      box.innerHTML = '<p class="muted">Add some meals to the plan first.</p>';
      return;
    }
    const rows = list.items.map((i) => `<tr>
        <td>${esc(i.display_name)}</td>
        <td>${i.total_grams !== null ? `${round(i.total_grams)} g` : esc(i.amounts.join("; "))}</td>
        <td class="src">${esc(i.recipes.join(", "))}</td>
      </tr>`).join("");
    const table = list.items.length
      ? `<div class="table-wrap"><table>
          <thead><tr><th>Ingredient</th><th>Amount</th><th>For</th></tr></thead>
          <tbody>${rows}</tbody></table></div>`
      : '<p class="muted">You already have everything.</p>';
    const have = list.excluded_have.length
      ? `<p class="muted">Already at home: ${list.excluded_have.map((i) => esc(i.display_name)).join(", ")}</p>` : "";
    box.innerHTML = `<p>${list.total_items} item${list.total_items === 1 ? "" : "s"} to buy for ${list.total_planned_meals} planned meal${list.total_planned_meals === 1 ? "" : "s"}.</p>${table}${have}`;
  } catch (err) { box.innerHTML = `<p class="error">${esc(err.message)}</p>`; }
});

// ---------- start ----------

async function loadStatus() {
  try {
    const s = await api("/api/status");
    $("#statusLine").textContent = s.ai_configured ? `AI model: ${s.ai_model}` : "AI not set up (no GEMINI_API_KEY)";
  } catch { /* footer only */ }
}


for (const [field, choices, selected, amounts] of [
  ["#aiIngredients", "#aiChoices", "#aiSelected", false],
  ["#addIngredient", "#addChoices", "#ingredientRows", true],
  ["#haveIngredients", "#haveChoices", "#haveSelected", false],
]) {
  const container = $(selected);
  const input = $(field);
  setupPicker(input, $(choices), () => selectedNames(container), name => addSelected(container, name, amounts, input));
}
loadIngredients();
loadRecipes(); loadCategories(); loadStatus();
route();
