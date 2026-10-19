(function () {
  const form = document.getElementById("pair-form");
  const input = document.getElementById("pair-token");
  const status = document.getElementById("pair-status");
  const token = new URLSearchParams(location.hash.slice(1)).get("token");
  const mobile = new URLSearchParams(location.search).get("target") === "mobile";
  history.replaceState(null, "", mobile ? "/pair?target=mobile" : "/pair");

  async function redeem(value) {
    const button = form.querySelector("button");
    button.disabled = true;
    status.textContent = "正在配对…";
    try {
      const response = await fetch("/api/pairing/redeem", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token: value }),
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.detail);
      input.value = "";
      location.replace(mobile ? "/mobile" : "/");
    } catch (error) {
      status.textContent = "配对失败：" + error.message;
      button.disabled = false;
    }
  }

  form.addEventListener("submit", (event) => {
    event.preventDefault();
    redeem(input.value.trim());
  });
  if (token) redeem(token);
})();
