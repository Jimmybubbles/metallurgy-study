// MetallurgyStudy — main.js

// Highlight active nav link based on current URL
document.addEventListener('DOMContentLoaded', () => {
  // Add smooth transition when navigating
  document.querySelectorAll('a[href]').forEach(a => {
    a.addEventListener('click', e => {
      const href = a.getAttribute('href');
      if (href && href.startsWith('/') && !href.startsWith('//') && !e.ctrlKey && !e.metaKey) {
        document.body.style.opacity = '0.7';
        document.body.style.transition = 'opacity 0.1s';
      }
    });
  });

  // Tooltips
  const tooltips = document.querySelectorAll('[data-bs-toggle="tooltip"]');
  tooltips.forEach(el => new bootstrap.Tooltip(el));

  // Auto-dismiss alerts after 5s
  document.querySelectorAll('.alert.fade.show').forEach(alert => {
    setTimeout(() => {
      const bs = bootstrap.Alert.getOrCreateInstance(alert);
      if (bs) bs.close();
    }, 5000);
  });
});
