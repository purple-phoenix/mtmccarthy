---
title: "Testing Modern Web Applications with Playwright"
date: "2024-05-01"
category: "Testing & Quality"
excerpt: "Learn how to build comprehensive test suites for modern web applications using Playwright, covering end-to-end testing, component testing, and best practices."
read_time: "12"
image_url: "/static/images/playwright-logo.png"
---

Testing is crucial for building reliable web applications. Playwright has emerged as a powerful tool for end-to-end testing, offering cross-browser support, reliable automation, and excellent developer experience. Whether you're building with React, Next.js, or traditional server-rendered apps, Playwright can help ensure your application works correctly.

## Why Playwright?

Playwright offers several advantages over other testing tools:

- **Cross-browser testing** (Chromium, Firefox, WebKit)
- **Auto-waiting**: Playwright waits for element actionability and retries web-first assertions
- **Reliable selectors**, plus test retries you can configure
- **Screenshot and video** capture for debugging
- **Network interception** for API mocking
- **Mobile device emulation**

## Setting Up Playwright

For a Node app with a dev script that serves port 3000, install Playwright Test and its browsers:

```bash
npm init -y
npm install -D @playwright/test
npx playwright install
```

Create a `playwright.config.ts` file:

```typescript
import { defineConfig, devices } from '@playwright/test';

export default defineConfig({
  testDir: './tests',
  fullyParallel: true,
  forbidOnly: !!process.env.CI,
  retries: process.env.CI ? 2 : 0,
  workers: process.env.CI ? 1 : undefined,
  reporter: 'html',
  use: {
    baseURL: 'http://localhost:3000',
    trace: 'on-first-retry',
  },
  projects: [
    {
      name: 'chromium',
      use: { ...devices['Desktop Chrome'] },
    },
    {
      name: 'firefox',
      use: { ...devices['Desktop Firefox'] },
    },
    {
      name: 'webkit',
      use: { ...devices['Desktop Safari'] },
    },
  ],
  webServer: {
    command: 'npm run dev',
    url: 'http://localhost:3000',
    reuseExistingServer: !process.env.CI,
  },
});
```

## Writing Your First Test

Here's a simple test for a homepage:

```typescript
import { test, expect } from '@playwright/test';

test('homepage loads correctly', async ({ page }) => {
  await page.goto('/');
  
  // Check page title
  await expect(page).toHaveTitle(/Matt McCarthy/);
  
  // Check heading
  const heading = page.getByRole('heading', { name: /Hi, I'm Matt/i });
  await expect(heading).toBeVisible();
  
  // Check the navigation link (the page has other links to /projects too)
  const projectsLink = page
    .getByRole('navigation')
    .getByRole('link', { name: 'Projects', exact: true });
  await expect(projectsLink).toBeVisible();
});
```

## Testing User Interactions

Test links, buttons, and user flows:

```typescript
test('contact section offers an email link', async ({ page }) => {
  await page.goto('/about#get-in-touch');

  // The Get In Touch section links to email rather than hosting a form
  const contact = page.locator('#get-in-touch');
  await expect(contact.locator('a[href^="mailto:"]')).toBeVisible();
});

test('navigation between pages', async ({ page }) => {
  await page.goto('/');

  // Click the Projects link in the visible desktop navigation
  await page
    .getByRole('navigation')
    .getByRole('link', { name: 'Projects', exact: true })
    .click();

  // Verify we're on projects page
  await expect(page).toHaveURL(/\/projects/);
  await expect(page.getByRole('heading', { name: 'Case Studies', exact: true })).toBeVisible();
});
```

## Testing API Interactions

Mock API responses for reliable testing. This example assumes the page fetches /api/projects from the browser and renders its returned titles. This portfolio renders projects on the server. A minimal fixture page for it, served by your test app at `/projects`, looks like this:

```html
<!doctype html><title>Fixture</title><ul id="list"></ul>
<script>
  fetch('/api/projects').then(r => r.json()).then(projects => {
    for (const p of projects) {
      const li = document.createElement('li');
      li.textContent = p.title;
      list.append(li);
    }
  });
</script>
```

```typescript
test('Fixture app loads projects from API', async ({ page }) => {
  // Intercept API request
  await page.route('**/api/projects', async route => {
    await route.fulfill({
      status: 200,
      contentType: 'application/json',
      body: JSON.stringify([
        {
          title: 'Test Project',
          description: 'A test project',
          tags: ['React', 'TypeScript']
        }
      ])
    });
  });
  
  await page.goto('/projects');
  
  // Verify project is displayed
  await expect(page.getByText('Test Project')).toBeVisible();
});
```

## Component Testing

For React/Next.js applications, test components in isolation. Set up Playwright's experimental React component-test project before using `mount`. For this example, use the experimental React component runner from Playwright 1.61.0.

```typescript
// ProjectCard.spec.tsx, run in the component-test project
import { test, expect } from '@playwright/experimental-ct-react';
import { ProjectCard } from './ProjectCard';

test('project card displays correctly', async ({ mount }) => {
  const component = await mount(
    <ProjectCard
      title="Test Project"
      description="Test description"
      tags={['React', 'TypeScript']}
    />
  );
  
  await expect(component.getByText('Test Project')).toBeVisible();
  await expect(component.getByText('Test description')).toBeVisible();
});
```

## Best Practices

### 1. Use Semantic Selectors

Prefer role-based and text-based selectors:

```typescript
// Good
await page.getByRole('button', { name: /submit/i }).click();
await page.getByLabel('Email').fill('test@example.com');

// Avoid
await page.click('#submit-button-123');
await page.fill('input[type="email"]', 'test@example.com');
```

### 2. Organize Tests Logically

Structure your test files by feature:

```
tests/
  ├── homepage.spec.ts
  ├── projects.spec.ts
  ├── blog.spec.ts
  └── contact.spec.ts
```

### 3. Use Page Object Model

Create reusable page objects:

```typescript
// pages/ProjectsPage.ts
import type { Page } from '@playwright/test';

export class ProjectsPage {
  constructor(private page: Page) {}

  async goto() {
    await this.page.goto('/projects');
  }

  getProjectLink(title: string) {
    return this.page
      .getByRole('heading', { name: title, exact: true })
      .getByRole('link', { name: title, exact: true });
  }

  async clickProject(title: string) {
    await this.getProjectLink(title).click();
  }
}

// tests/projects.spec.ts
import { test } from '@playwright/test';
import { ProjectsPage } from '../pages/ProjectsPage';

test('viewing project details', async ({ page }) => {
  const projectsPage = new ProjectsPage(page);
  await projectsPage.goto();
  await projectsPage.clickProject('LSTM Stock Price Prediction');
  // ...
});
```

### 4. Handle Async Operations

Playwright auto-waits, but be explicit when needed. Wait for the content a user would see rather than for the network to go quiet:

```typescript
// Wait for the rendered content
await page.goto('/projects');
await expect(page.getByRole('heading', { name: 'Case Studies', exact: true })).toBeVisible();
```

In the fixture app from the API example, register the wait before the action that triggers the request, so the response cannot arrive before you start listening:

```typescript
// Wait for API response
await page.route('**/api/projects', route => route.fulfill({ json: [{ title: 'Test Project' }] }));
const responsePromise = page.waitForResponse(r =>
  new URL(r.url()).pathname === '/api/projects' && r.status() === 200
);
await page.goto('/projects');
await responsePromise;
```

## Visual Regression Testing

Capture and compare screenshots:

```typescript
test('homepage visual regression', async ({ page }) => {
  await page.goto('/');
  await expect(page).toHaveScreenshot('homepage.png');
});
```

## Running Tests

Run tests in different modes:

```bash
# Run all tests
npx playwright test

# Run in UI mode (interactive)
npx playwright test --ui

# Run specific test file
npx playwright test projects.spec.ts

# Run in headed mode (see browser)
npx playwright test --headed

# Run on specific browser
npx playwright test --project=firefox
```

## CI/CD Integration

Add Playwright to your CI pipeline. This workflow assumes a Node-based app and a committed package lockfile.

```yaml
# .github/workflows/test.yml
name: Tests
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
      - uses: actions/setup-node@v7
        with: { node-version: '24' }
      - run: npm ci
      - run: npx playwright install --with-deps
      - run: npx playwright test
      - uses: actions/upload-artifact@v7
        if: always()
        with:
          name: playwright-report
          path: playwright-report/
```

## Real-World Example: Testing Thrive Beyond Coaching

In my Thrive Beyond Coaching project, I use Playwright to test:

- **Page navigation** across all routes
- **Contact form** submission and validation
- **Responsive design** on different screen sizes
- **Accessibility** with automated checks
- **Performance** metrics

This ensures the site works reliably for users seeking coaching services.

## Conclusion

Playwright makes comprehensive testing of modern web applications straightforward. Start with critical user flows, gradually expand coverage, and use Playwright's powerful features to catch bugs before they reach production. Good testing practices lead to more reliable applications and confident deployments.

