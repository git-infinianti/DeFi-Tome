// The picture in the details of a new asset (asset_details_fields.html): stores it and makes the icon.
// The form needs data-upload-url. It gets a "picture" event with detail.busy when storing begins and ends.
(() => {
    const byId = id => document.getElementById(id);
    const imageFile = byId('image-file');
    if (!imageFile) return;
    const form = imageFile.form;
    const imageStatus = byId('image-status');
    const icon = byId('id_details-icon');
    const iconPreview = byId('icon-preview');

    function showIcon() {
        iconPreview.hidden = !icon.value;
        if (icon.value) iconPreview.src = `data:image/png;base64,${icon.value}`;
    }

    // The Evrmore format wants a 32x32 PNG, so the chosen image is fitted into one.
    async function makeIcon(file) {
        const image = await createImageBitmap(file);
        const canvas = document.createElement('canvas');
        canvas.width = canvas.height = 32;
        const scale = 32 / Math.max(image.width, image.height);
        const width = image.width * scale;
        const height = image.height * scale;
        const context = canvas.getContext('2d');
        context.imageSmoothingQuality = 'high';
        context.drawImage(image, (32 - width) / 2, (32 - height) / 2, width, height);
        return canvas.toDataURL('image/png').split(',')[1];
    }

    const tell = busy => form.dispatchEvent(new CustomEvent('picture', {detail: {busy}}));

    // Uploaded right away, because the password question after this form can't carry a file along.
    imageFile.addEventListener('change', async () => {
        const file = imageFile.files[0];
        if (!file) return;
        tell(true);
        imageStatus.textContent = 'Storing the picture...';
        try {
            const body = new FormData();
            body.append('file', file);
            const response = await fetch(form.dataset.uploadUrl, {
                method: 'POST', body,
                headers: {'X-CSRFToken': form.querySelector('[name="csrfmiddlewaretoken"]').value},
            });
            const answer = await response.json();
            if (!response.ok) throw new Error(answer.error);
            byId('id_details-image_url').value = answer.url;
            imageStatus.textContent = 'Picture stored.';
            icon.value = await makeIcon(file);
            showIcon();
        } catch (error) {
            imageStatus.textContent = `Something went wrong with this picture: ${error.message}`;
        } finally {
            imageFile.value = '';
            tell(false);
        }
    });

    icon.addEventListener('input', showIcon);
    showIcon();
})();
