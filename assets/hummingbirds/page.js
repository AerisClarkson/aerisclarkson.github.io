const element = id => document.getElementById(id);
const [species, season, county] = ["species", "season", "county"].map(element);
const records = typeof hummingbirdRecords === "undefined" ? [] : hummingbirdRecords;
const counties = typeof hummingbirdCounties === "undefined" ? {} : hummingbirdCounties;
const profile = element("profile");
const scene = element("map-scene");
const showAllButton = element("show-all");
const resetButton = element("reset-map");
let showAll = false;
const ages = { HY: "Hatch year", AHY: "After hatch year", SY: "Second year", ASY: "After second year" };
const recentCount = 2; // Birds shown before a visitor picks a county.
const formatDate = date => new Date(date + "T00:00:00Z").toLocaleDateString("en-US", {
  year: "numeric", month: "short", day: "numeric", timeZone: "UTC"
});

for (const filter of [species, season, county]) {
  const values = [...new Set(records.map(bird => bird[filter.id]))].sort();
  for (const value of values) filter.add(new Option(value, value));
  filter.addEventListener("change", () => {
    if (filter === county) showAll = false;
    render();
  });
}

showAllButton.addEventListener("click", () => {
  county.value = "";
  showAll = true;
  render();
  element("gallery-title").focus({ preventScroll: true });
});

resetButton.addEventListener("click", () => {
  county.value = "";
  showAll = false;
  render();
  showAllButton.focus({ preventScroll: true });
});

function photo(filename, alt) {
  const image = document.createElement("img");
  image.src = "assets/hummingbirds/" + filename;
  image.alt = alt;
  image.loading = "lazy";
  return image;
}

function showProfile(bird) {
  const name = bird.species + " Hummingbird";
  element("profile-title").textContent = name;
  element("profile-details").textContent = [
    formatDate(bird.date), bird.county + " County, Texas",
    ages[bird.age] || bird.age, bird.sex === "M" ? "Male" : "Female"
  ].join(" · ");
  element("profile-story").textContent = bird.story || (bird.photos.length ? "" : "No photo available for this encounter.");
  element("profile-photos").replaceChildren(...bird.photos.map((file, i) => photo(file, name + ", photo " + (i + 1))));
  profile.showModal();
}

// Zoom the map to fit the given county centers, or show all of Texas if there are none.
function frameMap(points) {
  let scale = 1, x = 50, y = 50;
  if (points.length) {
    const [left, top] = [0, 1].map(axis => Math.min(...points.map(point => point[axis])));
    const [right, bottom] = [0, 1].map(axis => Math.max(...points.map(point => point[axis])));
    scale = Math.max(1, Math.min(4.5, 82 / Math.max(right - left, bottom - top, 1)));
    const edge = 50 / scale;
    x = Math.min(100 - edge, Math.max(edge, (left + right) / 2));
    y = Math.min(100 - edge, Math.max(edge, (top + bottom) / 2));
  }
  scene.style.setProperty("--map-scale", scale);
  scene.style.setProperty("--map-x", -x + "%");
  scene.style.setProperty("--map-y", -y + "%");
}

function render() {
  const matching = records.filter(bird =>
    (!species.value || bird.species === species.value) && (!season.value || bird.season === season.value)
  );
  const selected = county.value;
  frameMap(counties[selected]
    ? [counties[selected]]
    : [...new Set(matching.map(bird => bird.county))].map(name => counties[name]).filter(Boolean));
  resetButton.hidden = !selected && !showAll;
  element("gallery-title").textContent = selected ? selected + " County birds" : showAll ? "Bird gallery" : "Recently banded birds";

  scene.querySelectorAll(".marker").forEach(marker => marker.remove());
  for (const [name, [x, y]] of Object.entries(counties)) {
    const count = matching.filter(bird => bird.county === name).length;
    if ((!count && name !== selected) || (selected && name !== selected)) continue;
    const marker = document.createElement("button");
    marker.className = "marker";
    marker.style.left = x + "%";
    marker.style.top = y + "%";
    marker.textContent = count;
    marker.title = name + " County · " + count;
    marker.setAttribute("aria-label", name + " County, " + count + " records");
    marker.setAttribute("aria-pressed", String(county.value === name));
    marker.addEventListener("click", () => {
      county.value = county.value === name ? "" : name;
      showAll = false;
      render();
      element("gallery-title").focus({ preventScroll: matchMedia("(min-width: 52rem)").matches });
    });
    scene.append(marker);
  }

  const photosFirst = birds => birds.toSorted((a, b) => Number(b.photos.length > 0) - Number(a.photos.length > 0));
  const visible = selected ? photosFirst(matching.filter(bird => bird.county === selected))
    : showAll ? photosFirst(matching)
    : matching.filter(bird => bird.photos.length).toReversed()
      .toSorted((a, b) => b.date.localeCompare(a.date)).slice(0, recentCount);
  element("status").textContent = !records.length
    ? "The banding records could not be loaded."
    : selected || showAll
      ? visible.length + (visible.length === 1 ? " record" : " records") + (selected ? " in " + selected + " County" : "")
      : "Choose a county on the map or select Show all birds to see more.";
  const cards = visible.map(bird => {
    const card = document.createElement("button");
    card.className = "card";
    const name = document.createElement("strong");
    name.textContent = bird.species + " Hummingbird";
    const details = document.createElement("span");
    details.textContent = bird.county + " County · " + formatDate(bird.date);
    if (bird.photos.length) {
      card.append(photo(bird.photos[0], ""));
    } else {
      const empty = document.createElement("span");
      empty.className = "no-photo";
      empty.textContent = "No photo";
      card.append(empty);
    }
    card.append(name, details);
    card.addEventListener("click", () => showProfile(bird));
    return card;
  });
  // The first two birds sit beside the map; the rest continue in rows below it.
  element("gallery").replaceChildren(...cards.slice(0, 2));
  element("gallery-more").replaceChildren(...cards.slice(2));
}

render();

// Close a bird's profile when the visitor clicks outside the window.
document.getElementById("profile").addEventListener("click", event => {
  const box = event.currentTarget.getBoundingClientRect();
  const outside = event.clientX < box.left || event.clientX > box.right
    || event.clientY < box.top || event.clientY > box.bottom;
  if (event.target === event.currentTarget && outside) event.currentTarget.close();
});
