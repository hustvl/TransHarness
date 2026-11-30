const dialog = document.getElementById('figure-dialog');
const expanded = document.getElementById('expanded-figure');

for (const link of document.querySelectorAll('[data-enlarge]')) {
  link.addEventListener('click', event => {
    if (!dialog.showModal || event.ctrlKey || event.metaKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    expanded.src = link.href;
    expanded.alt = link.querySelector('img').alt;
    dialog.showModal();
  });
}

document.getElementById('close-figure').addEventListener('click', () => dialog.close());

const gainControls = document.querySelector('.gain-controls');
const gainRows = document.querySelectorAll('.gain-row');
const oneDecimal = value => value.toFixed(1).replace('-', '−');
gainControls.hidden = false;
gainControls.addEventListener('change', event => {
  const subset = event.target.value;
  for (const row of gainRows) {
    const [mean, low, high] = row.dataset[subset].split(',').map(Number);
    for (const [name, value] of [['mean', mean], ['low', low], ['high', high]]) {
      row.style.setProperty('--' + name, (value + 10) / 60 * 100 + '%');
    }
    row.querySelector('.gain-value strong').textContent = (mean > 0 ? '+' : '') + oneDecimal(mean);
    row.querySelector('.gain-value small').textContent = '[' + oneDecimal(low) + ', ' + oneDecimal(high) + ']';
  }
});

if ('IntersectionObserver' in window && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
  const reveal = new IntersectionObserver(entries => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      entry.target.animate(
        [{opacity: .76, transform: 'translateY(7px)'}, {opacity: 1, transform: 'translateY(0)'}],
        {duration: 320, easing: 'ease-out'}
      );
      reveal.unobserve(entry.target);
    }
  }, {threshold: .12});
  for (const figure of document.querySelectorAll('section .paper-figure, .gain-figure')) reveal.observe(figure);
}

const copyButton = document.getElementById('copy-citation');
const citation = document.getElementById('bibtex');
const copyStatus = document.getElementById('copy-status');
copyButton.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(citation.textContent);
    copyStatus.textContent = 'Citation copied.';
  } catch {
    const range = document.createRange();
    range.selectNodeContents(citation);
    const selection = window.getSelection();
    selection.removeAllRanges();
    selection.addRange(range);
    copyStatus.textContent = 'Citation selected. Use your copy shortcut.';
  }
});

fetch('resources.json').then(response => {
  if (!response.ok) throw new Error('Resource configuration unavailable');
  return response.json();
}).then(resources => {
  if (resources.code && /^https:\/\/github\.com\/[^/]+\/[^/]+\/?$/.test(resources.code)) {
    const repo = resources.code.replace(/\/$/, '');
    document.querySelector('[data-code-link]').href = repo;
    const branch = encodeURIComponent(resources.branch || 'main');
    for (const link of document.querySelectorAll('[data-repo-path]:not([data-code-link])')) {
      link.href = repo + '/blob/' + branch + '/' + link.dataset.repoPath;
    }
  }
}).catch(() => {});
