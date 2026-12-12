import QtQuick
import QtQuick.Controls
import QtQuick.Layouts

ApplicationWindow {
    title: "Qt Quick Fixture"
    visible: true
    width: 540
    height: 390

    ColumnLayout {
        TextField {
            id: name
            Accessible.name: "Name"
            text: "Hi"
        }
        CheckBox { text: "Visible" }
        Button {
            text: "Submit"
            onClicked: response.text = "Submitted " + name.text
        }
        Label {
            id: response
            text: "Waiting"
        }
    }
}
