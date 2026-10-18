// Keep native dialogs where supported; embedded browsers may reject prompt().
export async function textPrompt(message, initial = "", {secret = false} = {}) {
  try {
    return window.prompt(message, initial);
  } catch {
    return new Promise(resolve => {
      const dialog = document.createElement("dialog");
      const form = document.createElement("form");
      form.method = "dialog";
      const label = document.createElement("label");
      label.textContent = message;
      const input = document.createElement("input");
      input.type = secret ? "password" : "text";
      input.value = initial;
      label.append(input);
      const cancel = document.createElement("button");
      cancel.textContent = "取消";
      cancel.value = "cancel";
      const submit = document.createElement("button");
      submit.textContent = "确定";
      submit.value = "ok";
      form.append(label, submit, cancel);
      form.addEventListener("submit", event => {
        // Enter in the text field submits the primary action.
        dialog.returnValue = event.submitter === cancel ? "cancel" : "ok";
      });
      dialog.append(form);
      dialog.addEventListener("close", () => {
        const value = dialog.returnValue === "ok" ? input.value : null;
        dialog.remove();
        resolve(value);
      }, {once: true});
      document.body.append(dialog);
      dialog.showModal();
      input.focus();
      input.select();
    });
  }
}
