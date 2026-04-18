async function sendText() {
  const text = document.getElementById("textInput").value;

  await fetch("/print", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify({ text })
  });
}

async function sendImage() {
  const file = document.getElementById("imageInput").files[0];
  const formData = new FormData();
  formData.append("image", file);

  await fetch("/print-image", {
    method: "POST",
    body: formData
  });
}