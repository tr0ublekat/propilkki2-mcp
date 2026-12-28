const options = document.querySelectorAll('[data-option]');
function selectOption(active) {
  for (const option of options) {
    option.setAttribute('aria-pressed', option === active);
    document.getElementById(option.dataset.option).hidden = option !== active;
  }
}

for (const option of options) {
  option.addEventListener('click', () => selectOption(option));
}
selectOption(options[0]);

for (const block of document.querySelectorAll('pre')) {
  const copy = document.createElement('button');
  copy.type = 'button';
  copy.textContent = 'Copy';
  copy.addEventListener('click', async () => {
    const code = block.querySelector('code');
    try {
      await navigator.clipboard.writeText(code.textContent);
      copy.textContent = 'Copied';
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      copy.textContent = 'Ctrl+C';
    }
    setTimeout(() => { copy.textContent = 'Copy'; }, 1800);
  });
  block.append(copy);
}
